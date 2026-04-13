from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from apps.reviews.models import RepositorySnapshot, SymbolIndex
from apps.reviews.services.git import DiffFileChange
from apps.reviews.services.indexing import TreeSitterRepositoryIndexer


@dataclass
class ContextBundle:
    file_path: str
    language: str
    function_name: str
    start_line: int
    end_line: int
    markdown: str
    code_snippet: str


class CallgraphBuilder:
    def __init__(self) -> None:
        self.indexer = TreeSitterRepositoryIndexer()

    def build_for_changes(
        self,
        snapshot: RepositorySnapshot,
        repo_dir: Path,
        changes: list[DiffFileChange],
    ) -> list[ContextBundle]:
        symbols = self.indexer.collect_changed_symbols(snapshot, changes)
        bundles: list[ContextBundle] = []
        seen: set[int] = set()
        for symbol in symbols:
            if symbol.id in seen:
                continue
            bundles.append(self._bundle_for_symbol(snapshot, repo_dir, symbol, changes))
            seen.add(symbol.id)
        if bundles:
            return bundles
        for change in changes:
            fallback = self._fallback_bundle(snapshot, repo_dir, change)
            if fallback:
                bundles.append(fallback)
        return bundles

    def build_for_snapshot(
        self,
        snapshot: RepositorySnapshot,
        repo_dir: Path,
        *,
        max_symbols: int = 50,
    ) -> list[ContextBundle]:
        bundles = []
        symbols = snapshot.symbols.select_related("source_file").order_by("source_file__file_path", "start_line")[:max_symbols]
        for symbol in symbols:
            bundles.append(self._bundle_for_symbol(snapshot, repo_dir, symbol, []))
        return bundles

    def _bundle_for_symbol(
        self,
        snapshot: RepositorySnapshot,
        repo_dir: Path,
        symbol: SymbolIndex,
        changes: list[DiffFileChange],
    ) -> ContextBundle:
        outgoing_edges = list(
            snapshot.call_edges.filter(caller_symbol=symbol)
            .select_related("callee_symbol")
            .order_by("line_number")[:10]
        )
        incoming_edges = list(
            snapshot.call_edges.filter(callee_symbol=symbol)
            .select_related("caller_symbol")
            .order_by("line_number")[:10]
        )
        references = list(
            snapshot.reference_edges.filter(source_file=symbol.source_file)
            .order_by("line_number")[:10]
        )
        related_snippets = []
        for edge in outgoing_edges[:3]:
            if edge.callee_symbol and edge.callee_symbol.code_snippet:
                related_snippets.append(
                    "\n".join(
                        [
                            f"### 被调用符号 {edge.callee_symbol.qualified_name}",
                            f"```{symbol.source_file.language}",
                            edge.callee_symbol.code_snippet,
                            "```",
                        ]
                    )
                )
        changed_summary = self._change_summary(symbol.source_file.file_path, changes)
        markdown = "\n".join(
            [
                "# 全仓调用链上下文",
                f"- 快照提交: `{snapshot.commit_sha}`",
                f"- 检视范围: `{snapshot.scope}`",
                f"- 文件: `{symbol.source_file.file_path}`",
                f"- 语言: `{symbol.source_file.language}`",
                f"- 目标符号: `{symbol.qualified_name}`",
                f"- 变更行: `{changed_summary}`",
                "",
                "## 依赖引用",
                "\n".join(f"- {reference.target_name}" for reference in references) or "- 无",
                "",
                "## 当前符号定义",
                f"```{symbol.source_file.language}",
                symbol.code_snippet,
                "```",
                "",
                "## 向外调用",
                "\n".join(
                    f"- {edge.callee_symbol.qualified_name if edge.callee_symbol else edge.callee_name} (line {edge.line_number})"
                    for edge in outgoing_edges
                )
                or "- 无",
                "",
                "## 谁在调用它",
                "\n".join(
                    f"- {edge.caller_symbol.qualified_name if edge.caller_symbol else edge.caller_name} (line {edge.line_number})"
                    for edge in incoming_edges
                )
                or "- 无",
                "",
                "## 关联符号代码",
                "\n\n".join(related_snippets) or "无",
            ]
        )
        return ContextBundle(
            file_path=symbol.source_file.file_path,
            language=symbol.source_file.language,
            function_name=symbol.qualified_name,
            start_line=symbol.start_line,
            end_line=symbol.end_line,
            markdown=markdown,
            code_snippet=symbol.code_snippet,
        )

    def _fallback_bundle(
        self,
        snapshot: RepositorySnapshot,
        repo_dir: Path,
        change: DiffFileChange,
    ) -> ContextBundle | None:
        target_file = repo_dir / change.file_path
        if not target_file.exists():
            return None
        lines = target_file.read_text(encoding="utf-8", errors="ignore").splitlines()
        center = (change.added_lines or change.removed_lines or [1])[0]
        start = max(1, center - 20)
        end = min(len(lines), center + 20)
        snippet = "\n".join(lines[start - 1 : end])
        markdown = "\n".join(
            [
                "# 全仓调用链上下文",
                f"- 快照提交: `{snapshot.commit_sha}`",
                f"- 文件: `{change.file_path}`",
                f"- 语言: `{change.language}`",
                f"- 变更行: `{center}`",
                "",
                "## 变更附近代码",
                f"```{change.language}",
                snippet,
                "```",
            ]
        )
        return ContextBundle(
            file_path=change.file_path,
            language=change.language,
            function_name="GlobalScope",
            start_line=start,
            end_line=end,
            markdown=markdown,
            code_snippet=snippet,
        )

    def _change_summary(self, file_path: str, changes: list[DiffFileChange]) -> str:
        for change in changes:
            if change.file_path == file_path:
                lines = change.added_lines or change.removed_lines
                if not lines:
                    break
                return f"{min(lines)}-{max(lines)}"
        return "全仓上下文"
