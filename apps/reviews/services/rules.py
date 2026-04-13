from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

from apps.reviews.models import RuleItem, RulePack


DEFAULT_SYSTEM_PROMPT = """### Role & Objective
You are a Principal Code Security Auditor.
Your Prime Directive is zero false positives.
Return only valid JSON following the requested schema."""


@dataclass
class LoadedRule:
    rule_id: str
    name: str
    language: str
    system_prompt: str
    prompt_template: str
    model_metadata: dict


class RuleLoader:
    def load(self, rule_pack_id: int | None = None) -> list[LoadedRule]:
        if rule_pack_id:
            pack = RulePack.objects.get(id=rule_pack_id)
            items = pack.items.filter(enabled=True).order_by("id")
            return [self._from_model(item) for item in items]
        items = RuleItem.objects.filter(enabled=True, rule_pack__is_active=True).order_by("rule_pack_id", "id")
        if items.exists():
            return [self._from_model(item) for item in items]
        return self._load_markdown_rules()

    def _from_model(self, item: RuleItem) -> LoadedRule:
        return LoadedRule(
            rule_id=item.rule_id,
            name=item.name,
            language=item.language,
            system_prompt=item.system_prompt,
            prompt_template=item.prompt_template,
            model_metadata={"rule_pack_id": item.rule_pack_id, "rule_item_id": item.id},
        )

    def _load_markdown_rules(self) -> list[LoadedRule]:
        rules: list[LoadedRule] = []
        for path in sorted(Path(settings.RULES_ROOT).glob("*.md")):
            rules.append(
                LoadedRule(
                    rule_id=path.stem,
                    name=path.stem.replace("_", " "),
                    language="*",
                    system_prompt=DEFAULT_SYSTEM_PROMPT,
                    prompt_template=path.read_text(encoding="utf-8"),
                    model_metadata={"path": str(path)},
                )
            )
        return rules
