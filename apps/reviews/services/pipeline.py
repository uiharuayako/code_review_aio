from __future__ import annotations

import hashlib
import json

from django.db import transaction
from django.utils import timezone

from apps.reviews.models import (
    ArtifactType,
    RepositorySnapshot,
    ReviewArtifact,
    ReviewRequest,
    ReviewResultBranch,
    ReviewResultMR,
    ReviewScope,
    ReviewStage,
    ReviewTask,
    ReviewTaskStatus,
    RuleItem,
)
from apps.reviews.services.callgraph import CallgraphBuilder
from apps.reviews.services.codearts import CodeArtsClient, CodeArtsConfigurationError
from apps.reviews.services.export import ExcelExporter
from apps.reviews.services.git import GitWorkspaceManager
from apps.reviews.services.indexing import TreeSitterRepositoryIndexer
from apps.reviews.services.llm import LLMReviewClient, ReviewPayload, is_evidence_based
from apps.reviews.services.rules import RuleLoader


def normalize_snippet(snippet: str) -> str:
    return "\n".join(line.rstrip() for line in snippet.strip().splitlines())


def hash_text(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def build_dedupe_key(review_request: ReviewRequest, finding: dict) -> str:
    normalized_snippet_hash = hash_text(normalize_snippet(finding["code_snippet"]))
    scope_identity = str(review_request.mr_id) if review_request.scope == ReviewScope.MERGE_REQUEST else review_request.source_branch
    raw = "|".join(
        [
            review_request.scope,
            review_request.repo_url,
            scope_identity,
            review_request.target_commit,
            finding["rule_id"],
            finding["file_path"],
            finding["function_name"],
            normalized_snippet_hash,
        ]
    )
    return hash_text(raw)


class ReviewPipeline:
    def __init__(self) -> None:
        self.git_manager = GitWorkspaceManager()
        self.indexer = TreeSitterRepositoryIndexer()
        self.callgraph_builder = CallgraphBuilder()
        self.rule_loader = RuleLoader()
        self.llm_client = LLMReviewClient()
        self.codearts = CodeArtsClient()
        self.exporter = ExcelExporter()

    def run(self, task_id: str) -> None:
        task = (
            ReviewTask.objects.select_related("review_request", "review_request__repository")
            .get(id=task_id)
        )
        if task.status == ReviewTaskStatus.CANCELED:
            return
        try:
            review_request = task.review_request
            self._mark_task(task, ReviewTaskStatus.RUNNING, ReviewStage.PREPARE, "准备仓库")
            repo_dir = self.git_manager.prepare_workspace(
                review_request.repo_url,
                review_request.source_branch,
                review_request.target_branch,
                str(task.id),
            )
            source_commit = self.git_manager.resolve_commit(repo_dir, "HEAD")
            target_commit = self.git_manager.resolve_commit(repo_dir, f"origin/{review_request.target_branch}")
            review_request.target_commit = source_commit
            if not review_request.repository_id:
                review_request.repository = self.indexer.get_or_create_repository(
                    review_request.repo_url,
                    review_request.project_key,
                    review_request.target_branch,
                )
            review_request.save(update_fields=["target_commit", "repository"])

            diff_text, changes = self.git_manager.collect_diff(
                repo_dir,
                review_request.source_branch,
                review_request.target_branch,
            )
            ReviewArtifact.objects.create(
                review_task=task,
                artifact_type=ArtifactType.DIFF,
                content=diff_text,
                metadata={"file_count": len(changes)},
            )

            self._mark_task(task, ReviewTaskStatus.RUNNING, ReviewStage.INDEX, "构建全仓索引")
            snapshot = self.indexer.build_snapshot(
                review_request.repository,
                repo_dir,
                scope=review_request.scope,
                source_branch=review_request.source_branch,
                target_branch=review_request.target_branch,
                commit_sha=source_commit,
                base_commit_sha=target_commit,
            )
            task.snapshot = snapshot
            task.save(update_fields=["snapshot"])
            ReviewArtifact.objects.create(
                review_task=task,
                artifact_type=ArtifactType.SNAPSHOT,
                content=json.dumps(
                    {
                        "snapshot_id": str(snapshot.id),
                        "commit_sha": snapshot.commit_sha,
                        "base_commit_sha": snapshot.base_commit_sha,
                        "file_count": snapshot.file_count,
                        "symbol_count": snapshot.symbol_count,
                        "edge_count": snapshot.edge_count,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                metadata={"snapshot_id": str(snapshot.id)},
            )

            self._mark_task(task, ReviewTaskStatus.RUNNING, ReviewStage.CALLGRAPH, "生成全仓上下文")
            contexts = self._build_contexts(task, snapshot, repo_dir, changes)
            ReviewArtifact.objects.create(
                review_task=task,
                artifact_type=ArtifactType.CALLGRAPH,
                content="\n\n".join(context.markdown for context in contexts),
                metadata={"contexts": len(contexts), "snapshot_id": str(snapshot.id)},
            )

            self._mark_task(task, ReviewTaskStatus.RUNNING, ReviewStage.LLM, "调用模型检视")
            rules = self.rule_loader.load(review_request.rule_pack_id)
            for context in contexts:
                for rule in rules:
                    if rule.language not in {"*", context.language}:
                        continue
                    response = self.llm_client.review(
                        ReviewPayload(
                            context_markdown=context.markdown,
                            rule_id=rule.rule_id,
                            language=context.language,
                            file_path=context.file_path,
                        ),
                        rule.system_prompt,
                        rule.prompt_template,
                    )
                    ReviewArtifact.objects.create(
                        review_task=task,
                        artifact_type=ArtifactType.MODEL_RAW,
                        file_path=context.file_path,
                        content=json.dumps(response, ensure_ascii=False, indent=2),
                        metadata={"rule_id": rule.rule_id, "function_name": context.function_name},
                    )
                    if not response.get("has_issue"):
                        continue
                    self._persist_findings(
                        task,
                        snapshot,
                        context,
                        response["message"],
                        rule.model_metadata.get("rule_item_id"),
                    )

            self._mark_task(task, ReviewTaskStatus.RUNNING, ReviewStage.OUTPUT, "输出结果")
            if review_request.scope == ReviewScope.MERGE_REQUEST and review_request.write_back:
                self._write_back_results(task)
            if review_request.export_excel:
                export_path = self.exporter.export_task_results(task)
                ReviewArtifact.objects.create(
                    review_task=task,
                    artifact_type=ArtifactType.EXPORT,
                    file_path=str(export_path),
                )
            self._mark_task(task, ReviewTaskStatus.SUCCEEDED, ReviewStage.DONE, "检视完成")
        except Exception as exc:
            self._mark_task(task, ReviewTaskStatus.FAILED, task.stage, str(exc), failure_reason=str(exc))
            raise

    def _build_contexts(
        self,
        task: ReviewTask,
        snapshot: RepositorySnapshot,
        repo_dir,
        changes,
    ):
        review_request = task.review_request
        review_mode = review_request.metadata.get("review_mode", "delta")
        if review_mode == "full" and review_request.scope == ReviewScope.BRANCH:
            return self.callgraph_builder.build_for_snapshot(snapshot, repo_dir)
        if changes:
            return self.callgraph_builder.build_for_changes(snapshot, repo_dir, changes)
        return self.callgraph_builder.build_for_snapshot(snapshot, repo_dir)

    def _persist_findings(
        self,
        task: ReviewTask,
        snapshot: RepositorySnapshot,
        context,
        findings: list[dict],
        rule_item_id: int | None,
    ) -> None:
        rule_item = RuleItem.objects.filter(id=rule_item_id).first() if rule_item_id else None
        model = ReviewResultMR if task.review_request.scope == ReviewScope.MERGE_REQUEST else ReviewResultBranch
        for finding in findings:
            if not is_evidence_based(finding["justification"]):
                continue
            dedupe_key = build_dedupe_key(task.review_request, finding)
            defaults = {
                "review_request": task.review_request,
                "review_task": task,
                "snapshot": snapshot,
                "rule_item": rule_item,
                "repo_url": task.review_request.repo_url,
                "project_key": task.review_request.project_key,
                "target_commit": task.review_request.target_commit,
                "language": finding["language"],
                "file_path": finding["file_path"],
                "start_line": int(finding["start_line"]),
                "end_line": int(finding["end_line"]),
                "function_name": finding["function_name"],
                "code_snippet": finding["code_snippet"],
                "issue_detail": finding["issue_detail"],
                "suggestion": finding["suggestion"],
                "justification": finding["justification"],
                "normalized_snippet_hash": hash_text(normalize_snippet(finding["code_snippet"])),
                "request_payload_hash": hash_text(json.dumps(finding, ensure_ascii=False, sort_keys=True)),
                "metadata": {"context_function": context.function_name},
            }
            if model is ReviewResultMR:
                defaults["mr_id"] = task.review_request.mr_id or 0
            else:
                defaults["branch_name"] = task.review_request.source_branch
                defaults["baseline_branch"] = task.review_request.target_branch
                defaults["review_mode"] = task.review_request.metadata.get("review_mode", "delta")
            with transaction.atomic():
                result, created = model.objects.select_for_update().get_or_create(
                    dedupe_key=dedupe_key,
                    defaults=defaults,
                )
                if not created:
                    result.hit_count += 1
                    result.review_task = task
                    result.snapshot = snapshot
                    result.last_seen_at = timezone.now()
                    result.save(update_fields=["hit_count", "review_task", "snapshot", "last_seen_at"])

    def _write_back_results(self, task: ReviewTask) -> None:
        if not self.codearts.is_configured():
            return
        review_request = task.review_request
        try:
            mr_snapshot = self.codearts.get_merge_request(review_request.project_key, review_request.mr_id or 0)
        except CodeArtsConfigurationError:
            return
        results = ReviewResultMR.objects.filter(review_task=task).select_related("rule_item")
        for result in results:
            if result.external_comment_id or result.external_issue_id:
                continue
            body = "\n".join(
                [
                    f"规则：{result.rule_item.rule_id if result.rule_item else 'unknown'}",
                    f"问题：{result.issue_detail}",
                    f"建议：{result.suggestion}",
                    f"依据：{result.justification}",
                ]
            )
            if mr_snapshot.state in {"closed", "merged"}:
                issue_id = self.codearts.create_issue(
                    review_request.project_key,
                    f"[AI代码检视] {result.file_path}:{result.start_line}",
                    body,
                )
                result.external_issue_id = issue_id
            elif result.start_line:
                result.external_comment_id = self.codearts.create_inline_comment(
                    review_request.project_key,
                    review_request.mr_id or 0,
                    result.file_path,
                    result.start_line,
                    body,
                )
            else:
                result.external_comment_id = self.codearts.create_summary_comment(
                    review_request.project_key,
                    review_request.mr_id or 0,
                    body,
                )
            result.save(update_fields=["external_comment_id", "external_issue_id"])

    def _mark_task(
        self,
        task: ReviewTask,
        status: str,
        stage: str,
        message: str,
        *,
        failure_reason: str = "",
    ) -> None:
        should_increment_attempts = status == ReviewTaskStatus.RUNNING and task.status != ReviewTaskStatus.RUNNING
        task.status = status
        task.stage = stage
        task.progress_message = message
        if status == ReviewTaskStatus.RUNNING and not task.started_at:
            task.started_at = timezone.now()
        if status in {ReviewTaskStatus.SUCCEEDED, ReviewTaskStatus.FAILED, ReviewTaskStatus.CANCELED}:
            task.finished_at = timezone.now()
        if failure_reason:
            task.failure_reason = failure_reason
        if should_increment_attempts:
            task.attempts += 1
        task.save()
