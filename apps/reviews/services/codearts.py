from __future__ import annotations

import logging
from dataclasses import dataclass

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class CodeArtsConfigurationError(RuntimeError):
    pass


@dataclass
class MergeRequestSnapshot:
    mr_id: int
    state: str
    title: str
    web_url: str = ""


class CodeArtsClient:
    def __init__(self) -> None:
        self.base_url = settings.CODEARTS_BASE_URL
        self.token = settings.CODEARTS_API_TOKEN
        self.timeout = settings.CODEARTS_TIMEOUT

    def is_configured(self) -> bool:
        return bool(self.base_url and self.token)

    def _headers(self) -> dict[str, str]:
        if not self.is_configured():
            raise CodeArtsConfigurationError("CodeArts 配置缺失")
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    def _request(self, method: str, path: str, **kwargs):
        response = requests.request(
            method,
            f"{self.base_url}{path}",
            timeout=self.timeout,
            headers=self._headers(),
            **kwargs,
        )
        response.raise_for_status()
        if response.content:
            return response.json()
        return {}

    def get_merge_request(self, project_key: str, mr_id: int) -> MergeRequestSnapshot:
        data = self._request("GET", f"/api/v1/projects/{project_key}/merge-requests/{mr_id}")
        return MergeRequestSnapshot(
            mr_id=mr_id,
            state=str(data.get("state") or data.get("status") or "open").lower(),
            title=data.get("title", f"MR {mr_id}"),
            web_url=data.get("web_url", ""),
        )

    def create_inline_comment(self, project_key: str, mr_id: int, file_path: str, line: int, body: str) -> str:
        payload = {
            "body": body,
            "position": {"new_path": file_path, "new_line": line},
        }
        data = self._request("POST", f"/api/v1/projects/{project_key}/merge-requests/{mr_id}/comments", json=payload)
        return str(data.get("id") or data.get("comment_id") or "")

    def create_summary_comment(self, project_key: str, mr_id: int, body: str) -> str:
        payload = {"body": body}
        data = self._request("POST", f"/api/v1/projects/{project_key}/merge-requests/{mr_id}/notes", json=payload)
        return str(data.get("id") or data.get("note_id") or "")

    def create_issue(self, project_key: str, title: str, body: str) -> str:
        payload = {"title": title, "description": body}
        data = self._request("POST", f"/api/v1/projects/{project_key}/issues", json=payload)
        return str(data.get("id") or data.get("issue_id") or "")
