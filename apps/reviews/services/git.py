from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)


@dataclass
class DiffFileChange:
    file_path: str
    added_lines: list[int]
    removed_lines: list[int]
    language: str


def detect_language(file_path: str) -> str:
    suffix = Path(file_path).suffix.lower()
    if suffix == ".py":
        return "python"
    if suffix in {".java"}:
        return "java"
    if suffix in {".c", ".cc", ".cpp", ".cxx", ".h", ".hpp"}:
        return "cpp"
    if suffix == ".vue":
        return "vue"
    return "text"


class GitWorkspaceManager:
    def __init__(self, workspace_root: Path | None = None) -> None:
        self.workspace_root = workspace_root or settings.WORKSPACE_ROOT

    def _run(self, *args: str, cwd: Path | None = None) -> str:
        logger.info("git command: %s", " ".join(args))
        result = subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    def _repo_dir(self, repo_url: str, task_key: str) -> Path:
        slug = re.sub(r"[^a-zA-Z0-9_.-]+", "-", repo_url.rstrip("/").split("/")[-1].replace(".git", ""))
        path = self.workspace_root / f"{slug}-{task_key}"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def prepare_workspace(self, repo_url: str, source_branch: str, target_branch: str, task_key: str) -> Path:
        repo_dir = self._repo_dir(repo_url, task_key)
        auth_url = settings.build_authenticated_git_url(repo_url)
        git_dir = repo_dir / ".git"
        if not git_dir.exists():
            self._run("git", "clone", "--depth", str(settings.GIT_CLONE_DEPTH), auth_url, str(repo_dir))
        self._run("git", "remote", "set-url", "origin", auth_url, cwd=repo_dir)
        self._run("git", "fetch", "--prune", "origin", source_branch, target_branch, cwd=repo_dir)
        self._run("git", "checkout", "-B", source_branch, f"origin/{source_branch}", cwd=repo_dir)
        self._run("git", "reset", "--hard", f"origin/{source_branch}", cwd=repo_dir)
        return repo_dir

    def resolve_commit(self, repo_dir: Path, ref: str) -> str:
        return self._run("git", "rev-parse", ref, cwd=repo_dir)

    def collect_diff(self, repo_dir: Path, source_branch: str, target_branch: str) -> tuple[str, list[DiffFileChange]]:
        diff_text = self._run("git", "diff", "--unified=0", f"origin/{target_branch}...origin/{source_branch}", cwd=repo_dir)
        return diff_text, parse_unified_diff(diff_text)


def parse_unified_diff(diff_text: str) -> list[DiffFileChange]:
    changes: dict[str, DiffFileChange] = {}
    current_file = ""
    new_line = 0
    old_line = 0
    hunk_pattern = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
    for raw_line in diff_text.splitlines():
        if raw_line.startswith("+++ b/"):
            current_file = raw_line[6:]
            changes.setdefault(
                current_file,
                DiffFileChange(
                    file_path=current_file,
                    added_lines=[],
                    removed_lines=[],
                    language=detect_language(current_file),
                ),
            )
            continue
        match = hunk_pattern.match(raw_line)
        if match:
            old_line = int(match.group(1))
            new_line = int(match.group(2))
            continue
        if not current_file:
            continue
        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            changes[current_file].added_lines.append(new_line)
            new_line += 1
            continue
        if raw_line.startswith("-") and not raw_line.startswith("---"):
            changes[current_file].removed_lines.append(old_line)
            old_line += 1
            continue
        if raw_line.startswith(" "):
            new_line += 1
            old_line += 1
    return list(changes.values())
