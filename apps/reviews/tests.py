import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase

from apps.reviews.models import (
    Repository,
    ReviewIssueStatus,
    ReviewRequest,
    ReviewResultBranch,
    ReviewResultMR,
    ReviewScope,
    ReviewTask,
    RuleItem,
    RulePack,
)
from apps.reviews.services.callgraph import CallgraphBuilder
from apps.reviews.services.git import DiffFileChange
from apps.reviews.services.indexing import TreeSitterRepositoryIndexer
from apps.reviews.services.llm import validate_review_payload
from apps.reviews.services.pipeline import build_dedupe_key


class TestReviewServices(TestCase):
    def setUp(self):
        self.rule_pack = RulePack.objects.create(name="default", version="v1")
        self.rule_item = RuleItem.objects.create(
            rule_pack=self.rule_pack,
            rule_id="py-none-check",
            name="None 比较",
            language="python",
            system_prompt="system",
            prompt_template="template",
        )

    def test_validate_review_payload(self):
        payload = {
            "has_issue": True,
            "message": [
                {
                    "rule_id": "rule",
                    "language": "python",
                    "file_path": "a.py",
                    "start_line": 1,
                    "end_line": 2,
                    "function_name": "check",
                    "code_snippet": "if x == None:",
                    "issue_detail": "detail",
                    "suggestion": "suggestion",
                    "justification": "这是与规则完全匹配的事实性证据。",
                }
            ],
        }
        self.assertTrue(validate_review_payload(payload)["has_issue"])

    def test_build_dedupe_key_is_stable(self):
        request = ReviewRequest.objects.create(
            scope=ReviewScope.MERGE_REQUEST,
            repo_url="https://example.com/demo.git",
            project_key="demo",
            mr_id=1,
            source_branch="feature",
            target_branch="main",
            target_commit="abc123",
        )
        first = build_dedupe_key(
            request,
            {
                "rule_id": "r1",
                "file_path": "a.py",
                "function_name": "f",
                "code_snippet": "if x == None:\n    pass",
            },
        )
        second = build_dedupe_key(
            request,
            {
                "rule_id": "r1",
                "file_path": "a.py",
                "function_name": "f",
                "code_snippet": "if x == None:   \n    pass",
            },
        )
        self.assertEqual(first, second)

    def test_tree_sitter_snapshot_extracts_python_symbols(self):
        repository = Repository.objects.create(
            repo_url="https://example.com/demo.git",
            project_key="demo",
            default_branch="main",
        )
        with tempfile.TemporaryDirectory() as tempdir:
            repo_dir = Path(tempdir)
            (repo_dir / "demo.py").write_text(
                "import os\n\n\ndef helper():\n    return 1\n\n\ndef check_user(config):\n    return helper() + os.getenv('A', '1').count('1')\n",
                encoding="utf-8",
            )
            snapshot = TreeSitterRepositoryIndexer().build_snapshot(
                repository,
                repo_dir,
                scope=ReviewScope.BRANCH,
                source_branch="feature",
                target_branch="main",
                commit_sha="abc123",
                base_commit_sha="base123",
            )
        symbol_names = set(snapshot.symbols.values_list("qualified_name", flat=True))
        self.assertIn("helper", symbol_names)
        self.assertIn("check_user", symbol_names)
        self.assertTrue(snapshot.call_edges.filter(callee_name="helper").exists())

    def test_callgraph_context_contains_incoming_and_outgoing(self):
        repository = Repository.objects.create(
            repo_url="https://example.com/demo.git",
            project_key="demo2",
            default_branch="main",
        )
        with tempfile.TemporaryDirectory() as tempdir:
            repo_dir = Path(tempdir)
            (repo_dir / "demo.py").write_text(
                "def helper(value):\n    return value + 1\n\n\ndef check_user(config):\n    return helper(config)\n",
                encoding="utf-8",
            )
            snapshot = TreeSitterRepositoryIndexer().build_snapshot(
                repository,
                repo_dir,
                scope=ReviewScope.MERGE_REQUEST,
                source_branch="feature",
                target_branch="main",
                commit_sha="abc124",
                base_commit_sha="base124",
            )
            bundles = CallgraphBuilder().build_for_changes(
                snapshot,
                repo_dir,
                [DiffFileChange(file_path="demo.py", added_lines=[5], removed_lines=[], language="python")],
            )
        self.assertTrue(bundles)
        self.assertTrue(any("check_user" in bundle.function_name for bundle in bundles))
        self.assertTrue(any("向外调用" in bundle.markdown for bundle in bundles))


class TestReviewApi(TestCase):
    def setUp(self):
        self.client = Client()
        self.rule_pack = RulePack.objects.create(name="default-api", version="v1")
        RuleItem.objects.create(
            rule_pack=self.rule_pack,
            rule_id="py-none-check",
            name="None 比较",
            language="python",
            system_prompt="system",
            prompt_template="template",
        )
        self.user = get_user_model().objects.create_user(username="alice", password="test-pass-12345")

    @patch("apps.reviews.views.enqueue_review_task.delay")
    def test_create_review_task(self, mocked_delay):
        mocked_delay.return_value.id = "celery-1"
        response = self.client.post(
            "/api/reviews/mr",
            data=json.dumps(
                {
                    "repo_url": "https://example.com/repo.git",
                    "project_key": "proj",
                    "mr_id": 1,
                    "source_branch": "feature",
                    "target_branch": "main",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(ReviewTask.objects.count(), 1)
        self.assertEqual(ReviewTask.objects.first().review_request.scope, ReviewScope.MERGE_REQUEST)

    @patch("apps.reviews.views.enqueue_review_task.delay")
    def test_create_branch_review_task(self, mocked_delay):
        mocked_delay.return_value.id = "celery-branch-1"
        response = self.client.post(
            "/api/reviews/branch",
            data=json.dumps(
                {
                    "repo_url": "https://example.com/repo.git",
                    "project_key": "proj",
                    "source_branch": "feature/branch",
                    "target_branch": "main",
                    "review_mode": "full",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 202)
        request = ReviewTask.objects.first().review_request
        self.assertEqual(request.scope, ReviewScope.BRANCH)
        self.assertEqual(request.metadata["review_mode"], "full")

    def test_update_branch_result_status(self):
        self.client.force_login(self.user)
        review_request = ReviewRequest.objects.create(
            scope=ReviewScope.BRANCH,
            repo_url="https://example.com/repo.git",
            project_key="proj",
            source_branch="feature",
            target_branch="main",
            rule_pack=self.rule_pack,
        )
        task = ReviewTask.objects.create(review_request=review_request)
        result = ReviewResultBranch.objects.create(
            review_request=review_request,
            review_task=task,
            repo_url=review_request.repo_url,
            project_key="proj",
            target_commit="abc",
            language="python",
            file_path="demo.py",
            start_line=1,
            end_line=1,
            function_name="check",
            code_snippet="if x == None:",
            issue_detail="detail",
            suggestion="suggest",
            justification="这是事实性判断。",
            dedupe_key="branch-k1",
            normalized_snippet_hash="hash",
            rule_item=self.rule_pack.items.first(),
            branch_name="feature",
            baseline_branch="main",
            review_mode="delta",
        )
        response = self.client.post(
            f"/api/reviews/results/{result.id}/status",
            data=json.dumps({"status": ReviewIssueStatus.CODING}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        result.refresh_from_db()
        self.assertEqual(result.status, ReviewIssueStatus.CODING)

    def test_results_api_returns_branch_and_mr(self):
        self.client.force_login(self.user)
        review_request_mr = ReviewRequest.objects.create(
            scope=ReviewScope.MERGE_REQUEST,
            repo_url="https://example.com/repo.git",
            project_key="proj",
            mr_id=2,
            source_branch="feature-a",
            target_branch="main",
            rule_pack=self.rule_pack,
        )
        task_mr = ReviewTask.objects.create(review_request=review_request_mr)
        ReviewResultMR.objects.create(
            review_request=review_request_mr,
            review_task=task_mr,
            repo_url=review_request_mr.repo_url,
            project_key="proj",
            mr_id=2,
            target_commit="abc",
            language="python",
            file_path="a.py",
            start_line=1,
            end_line=1,
            function_name="check",
            code_snippet="if x == None:",
            issue_detail="detail",
            suggestion="suggest",
            justification="这是事实性判断。",
            dedupe_key="mr-k2",
            normalized_snippet_hash="hash",
            rule_item=self.rule_pack.items.first(),
        )
        review_request_branch = ReviewRequest.objects.create(
            scope=ReviewScope.BRANCH,
            repo_url="https://example.com/repo.git",
            project_key="proj",
            source_branch="feature-b",
            target_branch="main",
            rule_pack=self.rule_pack,
        )
        task_branch = ReviewTask.objects.create(review_request=review_request_branch)
        ReviewResultBranch.objects.create(
            review_request=review_request_branch,
            review_task=task_branch,
            repo_url=review_request_branch.repo_url,
            project_key="proj",
            target_commit="def",
            language="python",
            file_path="b.py",
            start_line=3,
            end_line=3,
            function_name="check_branch",
            code_snippet="return None",
            issue_detail="detail",
            suggestion="suggest",
            justification="这是事实性判断。",
            dedupe_key="branch-k2",
            normalized_snippet_hash="hash2",
            rule_item=self.rule_pack.items.first(),
            branch_name="feature-b",
            baseline_branch="main",
            review_mode="delta",
        )
        response = self.client.get("/api/reviews/results")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        scopes = {item["scope"] for item in payload["items"]}
        self.assertEqual(scopes, {ReviewScope.MERGE_REQUEST, ReviewScope.BRANCH})
