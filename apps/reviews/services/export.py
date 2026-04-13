from __future__ import annotations

from pathlib import Path

from django.conf import settings
from openpyxl import Workbook

from apps.reviews.models import ReviewResultBranch, ReviewResultMR, ReviewScope, ReviewTask


class ExcelExporter:
    def export_task_results(self, task: ReviewTask) -> Path:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Review Results"
        sheet.append(
            [
                "scope",
                "project_key",
                "target",
                "rule_id",
                "language",
                "file_path",
                "start_line",
                "end_line",
                "function_name",
                "issue_detail",
                "suggestion",
                "status",
            ]
        )
        results = self._get_results(task)
        for result in results:
            target = result.mr_id if hasattr(result, "mr_id") else result.branch_name
            sheet.append(
                [
                    task.review_request.scope,
                    result.project_key,
                    target,
                    result.rule_item.rule_id if result.rule_item else "",
                    result.language,
                    result.file_path,
                    result.start_line,
                    result.end_line,
                    result.function_name,
                    result.issue_detail,
                    result.suggestion,
                    result.status,
                ]
            )
        settings.EXPORT_ROOT.mkdir(parents=True, exist_ok=True)
        output_path = settings.EXPORT_ROOT / f"{task.id}.xlsx"
        workbook.save(output_path)
        return output_path

    def _get_results(self, task: ReviewTask):
        if task.review_request.scope == ReviewScope.BRANCH:
            return ReviewResultBranch.objects.filter(review_task=task).select_related("rule_item")
        return ReviewResultMR.objects.filter(review_task=task).select_related("rule_item")
