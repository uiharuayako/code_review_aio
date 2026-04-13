from __future__ import annotations

import json
import re
from dataclasses import dataclass

import requests
from django.conf import settings


UNCERTAIN_TERMS = ("可能", "疑似", "怀疑", "也许", "perhaps", "maybe", "potentially")


@dataclass
class ReviewPayload:
    context_markdown: str
    rule_id: str
    language: str
    file_path: str


def extract_json_block(raw_text: str) -> dict:
    candidate = raw_text.strip()
    fenced = re.search(r"```json\s*(\{.*\})\s*```", candidate, re.S)
    if fenced:
        candidate = fenced.group(1)
    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start >= 0 and end > start:
            candidate = candidate[start : end + 1]
    return json.loads(candidate)


def validate_review_payload(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("模型返回不是对象")
    if "has_issue" not in data or "message" not in data:
        raise ValueError("模型返回缺少 has_issue 或 message")
    if not isinstance(data["message"], list):
        raise ValueError("message 必须是数组")
    normalized = {"has_issue": bool(data["has_issue"]), "message": []}
    for item in data["message"]:
        required_keys = [
            "rule_id",
            "language",
            "file_path",
            "start_line",
            "end_line",
            "function_name",
            "code_snippet",
            "issue_detail",
            "suggestion",
            "justification",
        ]
        if not all(key in item for key in required_keys):
            raise ValueError("模型结果字段不完整")
        normalized["message"].append(item)
    return normalized


def is_evidence_based(justification: str) -> bool:
    lowered = justification.lower()
    return not any(term in lowered for term in UNCERTAIN_TERMS)


class LLMReviewClient:
    def review(self, payload: ReviewPayload, system_prompt: str, prompt_template: str) -> dict:
        if not settings.OPENAI_COMPATIBLE_BASE_URL or not settings.OPENAI_COMPATIBLE_API_KEY:
            return {"has_issue": False, "message": []}
        response = requests.post(
            f"{settings.OPENAI_COMPATIBLE_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {settings.OPENAI_COMPATIBLE_API_KEY}",
                "Content-Type": "application/json",
            },
            timeout=settings.OPENAI_TIMEOUT,
            json={
                "model": settings.OPENAI_COMPATIBLE_MODEL,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": "\n\n".join(
                            [
                                prompt_template,
                                f"## 文件\n{payload.file_path}",
                                f"## 语言\n{payload.language}",
                                "## 调用链上下文",
                                payload.context_markdown,
                            ]
                        ),
                    },
                ],
            },
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        return validate_review_payload(extract_json_block(content))
