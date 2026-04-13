from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from django.db import transaction

from apps.reviews.models import (
    CallEdge,
    ReferenceEdge,
    Repository,
    RepositorySnapshot,
    ReviewScope,
    SnapshotStatus,
    SourceFileIndex,
    SymbolIndex,
)
from apps.reviews.services.git import DiffFileChange, detect_language

try:
    from tree_sitter import Language, Node, Parser
    import tree_sitter_cpp
    import tree_sitter_java
    import tree_sitter_javascript
    import tree_sitter_python
except ImportError:  # pragma: no cover - dependency fallback
    Language = None
    Node = None
    Parser = None
    tree_sitter_cpp = None
    tree_sitter_java = None
    tree_sitter_javascript = None
    tree_sitter_python = None

logger = logging.getLogger(__name__)


@dataclass
class ParsedSymbol:
    symbol_key: str
    name: str
    qualified_name: str
    symbol_type: str
    start_line: int
    end_line: int
    signature: str
    code_snippet: str
    parent_symbol_key: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass
class ParsedCall:
    caller_symbol_key: str | None
    caller_name: str
    callee_name: str
    line_number: int
    metadata: dict = field(default_factory=dict)


@dataclass
class ParsedReference:
    source_symbol_key: str | None
    reference_type: str
    target_name: str
    line_number: int
    metadata: dict = field(default_factory=dict)


@dataclass
class ParsedFile:
    file_path: str
    language: str
    checksum: str
    line_count: int
    metadata: dict
    symbols: list[ParsedSymbol] = field(default_factory=list)
    calls: list[ParsedCall] = field(default_factory=list)
    references: list[ParsedReference] = field(default_factory=list)


class TreeSitterRepositoryIndexer:
    SCRIPT_BLOCK_PATTERN = re.compile(r"<script(?:\s+setup)?[^>]*>(.*?)</script>", re.S | re.I)
    SUPPORTED_LANGUAGES = {"python", "java", "cpp", "vue"}
    IGNORED_DIRS = {".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__", "runtime"}

    def __init__(self) -> None:
        self.parsers = self._build_parsers()

    def _build_parsers(self) -> dict[str, Parser]:
        if Parser is None or Language is None:
            return {}
        parser_map: dict[str, Parser] = {}
        languages = {
            "python": tree_sitter_python,
            "java": tree_sitter_java,
            "cpp": tree_sitter_cpp,
            "javascript": tree_sitter_javascript,
        }
        for key, module in languages.items():
            parser = Parser()
            parser.language = Language(module.language())
            parser_map[key] = parser
        return parser_map

    def is_available(self) -> bool:
        return bool(self.parsers)

    def get_or_create_repository(self, repo_url: str, project_key: str, default_branch: str) -> Repository:
        repository, created = Repository.objects.get_or_create(
            repo_url=repo_url,
            defaults={"project_key": project_key, "default_branch": default_branch},
        )
        if not created:
            updates = []
            if repository.project_key != project_key:
                repository.project_key = project_key
                updates.append("project_key")
            if repository.default_branch != default_branch:
                repository.default_branch = default_branch
                updates.append("default_branch")
            if updates:
                repository.save(update_fields=updates + ["updated_at"])
        return repository

    def build_snapshot(
        self,
        repository: Repository,
        repo_dir: Path,
        *,
        scope: str,
        source_branch: str,
        target_branch: str,
        commit_sha: str,
        base_commit_sha: str = "",
        force: bool = False,
    ) -> RepositorySnapshot:
        snapshot, created = RepositorySnapshot.objects.get_or_create(
            repository=repository,
            scope=scope,
            source_branch=source_branch,
            target_branch=target_branch,
            commit_sha=commit_sha,
            defaults={"base_commit_sha": base_commit_sha, "status": SnapshotStatus.PENDING},
        )
        if not created and snapshot.status == SnapshotStatus.READY and not force:
            return snapshot
        snapshot.base_commit_sha = base_commit_sha
        snapshot.status = SnapshotStatus.BUILDING
        snapshot.last_error = ""
        snapshot.save(update_fields=["base_commit_sha", "status", "last_error", "updated_at"])
        try:
            self._rebuild_snapshot(snapshot, repo_dir)
        except Exception as exc:
            snapshot.status = SnapshotStatus.FAILED
            snapshot.last_error = str(exc)
            snapshot.save(update_fields=["status", "last_error", "updated_at"])
            raise
        return snapshot

    def _rebuild_snapshot(self, snapshot: RepositorySnapshot, repo_dir: Path) -> None:
        parsed_files = []
        for path in self._iter_source_files(repo_dir):
            parsed = self._parse_file(path, repo_dir)
            if parsed:
                parsed_files.append(parsed)
        with transaction.atomic():
            snapshot.files.all().delete()
            snapshot.symbols.all().delete()
            snapshot.call_edges.all().delete()
            snapshot.reference_edges.all().delete()
            symbol_db_map: dict[str, SymbolIndex] = {}
            pending_calls: list[tuple[ParsedFile, ParsedCall, SourceFileIndex]] = []
            pending_refs: list[tuple[ParsedFile, ParsedReference, SourceFileIndex]] = []
            for parsed in parsed_files:
                file_index = SourceFileIndex.objects.create(
                    snapshot=snapshot,
                    file_path=parsed.file_path,
                    language=parsed.language,
                    checksum=parsed.checksum,
                    line_count=parsed.line_count,
                    symbol_count=len(parsed.symbols),
                    metadata=parsed.metadata,
                )
                for symbol in parsed.symbols:
                    parent = symbol_db_map.get(symbol.parent_symbol_key or "")
                    symbol_db = SymbolIndex.objects.create(
                        snapshot=snapshot,
                        source_file=file_index,
                        parent_symbol=parent,
                        symbol_key=symbol.symbol_key,
                        name=symbol.name,
                        qualified_name=symbol.qualified_name,
                        symbol_type=symbol.symbol_type,
                        signature=symbol.signature,
                        start_line=symbol.start_line,
                        end_line=symbol.end_line,
                        code_snippet=symbol.code_snippet,
                        metadata=symbol.metadata,
                    )
                    symbol_db_map[symbol.symbol_key] = symbol_db
                pending_calls.extend((parsed, call, file_index) for call in parsed.calls)
                pending_refs.extend((parsed, ref, file_index) for ref in parsed.references)

            simple_name_map: dict[str, list[SymbolIndex]] = {}
            qualified_name_map: dict[str, SymbolIndex] = {}
            for symbol in symbol_db_map.values():
                simple_name_map.setdefault(symbol.name, []).append(symbol)
                qualified_name_map[symbol.qualified_name] = symbol

            edge_count = 0
            for _, call, file_index in pending_calls:
                caller_symbol = symbol_db_map.get(call.caller_symbol_key or "")
                callee_symbol = self._resolve_callee(call.callee_name, caller_symbol, simple_name_map, qualified_name_map)
                CallEdge.objects.create(
                    snapshot=snapshot,
                    source_file=file_index,
                    caller_symbol=caller_symbol,
                    callee_symbol=callee_symbol,
                    caller_name=call.caller_name,
                    callee_name=call.callee_name,
                    line_number=call.line_number,
                    metadata=call.metadata,
                )
                edge_count += 1

            for _, reference, file_index in pending_refs:
                ReferenceEdge.objects.create(
                    snapshot=snapshot,
                    source_file=file_index,
                    source_symbol=symbol_db_map.get(reference.source_symbol_key or ""),
                    reference_type=reference.reference_type,
                    target_name=reference.target_name,
                    line_number=reference.line_number,
                    metadata=reference.metadata,
                )

            snapshot.status = SnapshotStatus.READY
            snapshot.file_count = len(parsed_files)
            snapshot.symbol_count = len(symbol_db_map)
            snapshot.edge_count = edge_count
            snapshot.metadata = {
                "languages": sorted({parsed.language for parsed in parsed_files}),
                "has_tree_sitter": self.is_available(),
            }
            snapshot.save(
                update_fields=[
                    "status",
                    "file_count",
                    "symbol_count",
                    "edge_count",
                    "metadata",
                    "updated_at",
                ]
            )

    def collect_changed_symbols(
        self,
        snapshot: RepositorySnapshot,
        changes: list[DiffFileChange],
    ) -> list[SymbolIndex]:
        symbols: list[SymbolIndex] = []
        seen: set[int] = set()
        for change in changes:
            file_index = snapshot.files.filter(file_path=change.file_path).first()
            if not file_index:
                continue
            change_lines = change.added_lines or change.removed_lines or [1]
            matched = file_index.symbols.filter(
                start_line__lte=max(change_lines),
                end_line__gte=min(change_lines),
            ).order_by("start_line")
            if not matched.exists():
                matched = file_index.symbols.all().order_by("start_line")[:1]
            for symbol in matched:
                if symbol.id not in seen:
                    symbols.append(symbol)
                    seen.add(symbol.id)
        return symbols

    def _resolve_callee(
        self,
        callee_name: str,
        caller_symbol: SymbolIndex | None,
        simple_name_map: dict[str, list[SymbolIndex]],
        qualified_name_map: dict[str, SymbolIndex],
    ) -> SymbolIndex | None:
        if callee_name in qualified_name_map:
            return qualified_name_map[callee_name]
        short_name = callee_name.split(".")[-1].split("::")[-1]
        candidates = simple_name_map.get(short_name, [])
        if len(candidates) == 1:
            return candidates[0]
        if caller_symbol:
            same_file = [candidate for candidate in candidates if candidate.source_file_id == caller_symbol.source_file_id]
            if len(same_file) == 1:
                return same_file[0]
        return None

    def _iter_source_files(self, repo_dir: Path):
        for path in repo_dir.rglob("*"):
            if not path.is_file():
                continue
            if any(part in self.IGNORED_DIRS for part in path.parts):
                continue
            relative = path.relative_to(repo_dir).as_posix()
            if detect_language(relative) in self.SUPPORTED_LANGUAGES:
                yield path

    def _parse_file(self, path: Path, repo_dir: Path) -> ParsedFile | None:
        file_path = path.relative_to(repo_dir).as_posix()
        language = detect_language(file_path)
        source = path.read_text(encoding="utf-8", errors="ignore")
        checksum = hashlib.sha256(source.encode("utf-8")).hexdigest()
        parsed = ParsedFile(
            file_path=file_path,
            language=language,
            checksum=checksum,
            line_count=len(source.splitlines()),
            metadata={"parser": "tree-sitter" if self.is_available() else "fallback"},
        )
        if not self.is_available():
            return parsed
        if language == "vue":
            blocks = list(self.SCRIPT_BLOCK_PATTERN.finditer(source))
            if not blocks:
                return parsed
            for match in blocks:
                block_source = match.group(1)
                line_offset = source[: match.start(1)].count("\n")
                self._parse_source_segment(parsed, block_source, "javascript", line_offset)
            return parsed
        parser_language = "cpp" if language == "cpp" else language
        self._parse_source_segment(parsed, source, parser_language, 0)
        return parsed

    def _parse_source_segment(self, parsed: ParsedFile, source: str, parser_language: str, line_offset: int) -> None:
        parser = self.parsers.get(parser_language)
        if not parser:
            return
        source_bytes = source.encode("utf-8")
        tree = parser.parse(source_bytes)
        self._walk_tree(
            node=tree.root_node,
            source_bytes=source_bytes,
            file_path=parsed.file_path,
            language=parsed.language,
            line_offset=line_offset,
            symbols=parsed.symbols,
            calls=parsed.calls,
            references=parsed.references,
            stack=[],
        )

    def _walk_tree(
        self,
        *,
        node: Node,
        source_bytes: bytes,
        file_path: str,
        language: str,
        line_offset: int,
        symbols: list[ParsedSymbol],
        calls: list[ParsedCall],
        references: list[ParsedReference],
        stack: list[ParsedSymbol],
    ) -> None:
        symbol = self._build_symbol(node, source_bytes, file_path, language, line_offset, stack)
        current_stack = stack
        if symbol:
            symbols.append(symbol)
            current_stack = [*stack, symbol]
        else:
            call = self._build_call(node, source_bytes, line_offset, current_stack)
            if call:
                calls.append(call)
            reference = self._build_reference(node, source_bytes, line_offset, current_stack, language)
            if reference:
                references.append(reference)
        for child in node.children:
            self._walk_tree(
                node=child,
                source_bytes=source_bytes,
                file_path=file_path,
                language=language,
                line_offset=line_offset,
                symbols=symbols,
                calls=calls,
                references=references,
                stack=current_stack,
            )

    def _build_symbol(
        self,
        node: Node,
        source_bytes: bytes,
        file_path: str,
        language: str,
        line_offset: int,
        stack: list[ParsedSymbol],
    ) -> ParsedSymbol | None:
        symbol_type = ""
        name = ""
        signature = ""
        if language == "python":
            if node.type == "function_definition":
                symbol_type = "function"
                name = self._field_text(node, "name", source_bytes)
                signature = self._field_text(node, "parameters", source_bytes)
            elif node.type == "class_definition":
                symbol_type = "class"
                name = self._field_text(node, "name", source_bytes)
        elif language == "java":
            if node.type in {"class_declaration", "interface_declaration", "enum_declaration"}:
                symbol_type = "class"
                name = self._field_text(node, "name", source_bytes)
            elif node.type in {"method_declaration", "constructor_declaration"}:
                symbol_type = "function"
                name = self._field_text(node, "name", source_bytes)
                signature = self._field_text(node, "parameters", source_bytes)
        elif language == "cpp":
            if node.type in {"class_specifier", "struct_specifier"}:
                symbol_type = "class"
                name = self._field_text(node, "name", source_bytes) or self._first_identifier(node, source_bytes)
            elif node.type == "function_definition":
                symbol_type = "function"
                declarator = node.child_by_field_name("declarator") or node
                name = self._first_identifier(declarator, source_bytes)
                signature = self._node_text(declarator, source_bytes)
        elif language == "vue":
            if node.type in {"class_declaration"}:
                symbol_type = "class"
                name = self._field_text(node, "name", source_bytes)
            elif node.type in {"function_declaration", "method_definition"}:
                symbol_type = "function"
                name = self._field_text(node, "name", source_bytes) or self._first_identifier(node, source_bytes)
                signature = self._field_text(node, "parameters", source_bytes)
            elif node.type == "variable_declarator":
                value = node.child_by_field_name("value")
                if value and value.type in {"arrow_function", "function_expression"}:
                    symbol_type = "function"
                    name = self._field_text(node, "name", source_bytes) or self._first_identifier(node, source_bytes)
        if not symbol_type or not name:
            return None
        parent = stack[-1] if stack else None
        qualified_name = name if not parent else f"{parent.qualified_name}.{name}"
        start_line = node.start_point[0] + 1 + line_offset
        end_line = node.end_point[0] + 1 + line_offset
        symbol_key = f"{file_path}:{qualified_name}:{start_line}:{end_line}"
        return ParsedSymbol(
            symbol_key=symbol_key,
            name=name,
            qualified_name=qualified_name,
            symbol_type=symbol_type,
            start_line=start_line,
            end_line=end_line,
            signature=signature.strip(),
            code_snippet=self._node_text(node, source_bytes),
            parent_symbol_key=parent.symbol_key if parent else None,
            metadata={"language": language},
        )

    def _build_call(
        self,
        node: Node,
        source_bytes: bytes,
        line_offset: int,
        stack: list[ParsedSymbol],
    ) -> ParsedCall | None:
        callee_name = ""
        if node.type == "call":
            callee_name = self._call_target_name(node.child_by_field_name("function"), source_bytes)
        elif node.type == "method_invocation":
            callee_name = self._field_text(node, "name", source_bytes) or self._first_identifier(node, source_bytes)
        elif node.type == "object_creation_expression":
            callee_name = self._field_text(node, "type", source_bytes) or self._first_identifier(node, source_bytes)
        elif node.type == "call_expression":
            callee_name = self._call_target_name(node.child_by_field_name("function"), source_bytes)
        if not callee_name:
            return None
        caller = stack[-1] if stack else None
        return ParsedCall(
            caller_symbol_key=caller.symbol_key if caller else None,
            caller_name=caller.qualified_name if caller else "GlobalScope",
            callee_name=callee_name,
            line_number=node.start_point[0] + 1 + line_offset,
            metadata={},
        )

    def _build_reference(
        self,
        node: Node,
        source_bytes: bytes,
        line_offset: int,
        stack: list[ParsedSymbol],
        language: str,
    ) -> ParsedReference | None:
        target_name = ""
        reference_type = ""
        if language == "python" and node.type in {"import_statement", "import_from_statement"}:
            reference_type = "import"
            target_name = self._node_text(node, source_bytes).replace("\n", " ").strip()
        elif language == "java" and node.type == "import_declaration":
            reference_type = "import"
            target_name = self._node_text(node, source_bytes).replace("\n", " ").strip()
        elif language == "cpp" and node.type == "preproc_include":
            reference_type = "include"
            target_name = self._node_text(node, source_bytes).replace("\n", " ").strip()
        elif language == "vue" and node.type == "import_statement":
            reference_type = "import"
            target_name = self._node_text(node, source_bytes).replace("\n", " ").strip()
        if not target_name:
            return None
        current_symbol = stack[-1] if stack else None
        return ParsedReference(
            source_symbol_key=current_symbol.symbol_key if current_symbol else None,
            reference_type=reference_type,
            target_name=target_name,
            line_number=node.start_point[0] + 1 + line_offset,
            metadata={},
        )

    def _field_text(self, node: Node, field_name: str, source_bytes: bytes) -> str:
        child = node.child_by_field_name(field_name)
        return self._node_text(child, source_bytes) if child else ""

    def _node_text(self, node: Node | None, source_bytes: bytes) -> str:
        if node is None:
            return ""
        return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="ignore")

    def _first_identifier(self, node: Node | None, source_bytes: bytes) -> str:
        if node is None:
            return ""
        if node.type in {"identifier", "field_identifier", "type_identifier", "property_identifier", "destructor_name"}:
            return self._node_text(node, source_bytes)
        for child in node.children:
            text = self._first_identifier(child, source_bytes)
            if text:
                return text
        return ""

    def _call_target_name(self, node: Node | None, source_bytes: bytes) -> str:
        if node is None:
            return ""
        if node.type in {"identifier", "field_identifier", "property_identifier", "type_identifier"}:
            return self._node_text(node, source_bytes)
        for field_name in ("attribute", "property", "name", "function", "object"):
            child = node.child_by_field_name(field_name)
            if child:
                text = self._call_target_name(child, source_bytes)
                if text:
                    return text
        return self._first_identifier(node, source_bytes)
