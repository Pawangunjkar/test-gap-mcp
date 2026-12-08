"""
Read-only git repository helpers: ref validation, `git show`, `git blame --porcelain`,
merge-base, unified=0 diff hunks, and 90-day commit churn counts.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
Ported from java-incident-triage-mcp.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from test_gap_mcp.safety import resolve_allowed, run_git, validate_git_ref

if TYPE_CHECKING:
    from test_gap_mcp.context import GapContext


@dataclass
class BlameEntry:
    line_no: int
    sha: str
    author: str
    email: str
    timestamp: int
    summary: str
    content: str

    def date_str(self) -> str:
        return datetime.fromtimestamp(self.timestamp, tz=timezone.utc).strftime("%Y-%m-%d")


def detect_git_root(repo_path: str | Path, ctx: "GapContext") -> Optional[Path]:
    """Return resolved git top-level root, or None if `repo_path` is not a git repo."""
    safe_dir = resolve_allowed(repo_path, ctx.settings.allowed_roots)
    code, out, _ = run_git(["rev-parse", "--show-toplevel"], safe_dir, ctx)
    if code != 0 or not out.strip():
        return None
    try:
        return resolve_allowed(out.strip(), ctx.settings.allowed_roots)
    except Exception:
        return Path(out.strip()).resolve()


def resolve_ref(repo_root: Path, ref: str, ctx: "GapContext") -> tuple[Optional[str], Optional[str]]:
    """Resolve `ref` (or 'HEAD' when empty) to a commit SHA; return 5 recent tags on failure."""
    raw_ref = ref.strip() or "HEAD"
    validated = validate_git_ref(raw_ref)
    code, out, err = run_git(["rev-parse", "--verify", f"{validated}^{{commit}}"], repo_root, ctx)
    if code == 0 and out.strip():
        return out.strip(), None

    t_code, t_out, _ = run_git(["tag", "--sort=-creatordate"], repo_root, ctx)
    tags = [t.strip() for t in t_out.splitlines() if t.strip()][:5] if t_code == 0 else []
    tag_hint = f" Recent tags: {', '.join(tags)}." if tags else ""
    return None, f"❌ Unknown git ref {raw_ref!r}: {err.strip() or 'not found'}.{tag_hint}"


def git_show_file(repo_root: Path, rel_posix: str, ref: str, ctx: "GapContext") -> Optional[list[str]]:
    """Read file lines at `ref` using `git show <ref>:<path>`."""
    safe_ref = validate_git_ref(ref)
    code, out, _ = run_git(["show", f"{safe_ref}:{rel_posix}"], repo_root, ctx)
    if code != 0:
        return None
    return out.splitlines()


def git_blame_range(
    repo_root: Path,
    rel_posix: str,
    start_line: int,
    end_line: int,
    ref: str,
    ctx: "GapContext",
) -> list[BlameEntry]:
    """Run `git blame --porcelain -w -L a,b <ref> -- <path>` and parse entries."""
    safe_ref = validate_git_ref(ref)
    code, out, _ = run_git(
        ["blame", "--porcelain", "-w", "-L", f"{max(1, start_line)},{max(1, end_line)}", safe_ref, "--", rel_posix],
        repo_root,
        ctx,
    )
    if code != 0 or not out.strip():
        return []

    commit_meta: dict[str, dict[str, str]] = {}
    entries: list[BlameEntry] = []
    cur_sha = ""
    cur_line = 0

    for raw in out.splitlines():
        if raw.startswith("\t"):
            meta = commit_meta.get(cur_sha, {})
            entries.append(
                BlameEntry(
                    line_no=cur_line,
                    sha=cur_sha,
                    author=meta.get("author", "unknown"),
                    email=meta.get("author-mail", ""),
                    timestamp=int(meta.get("author-time", "0") or 0),
                    summary=meta.get("summary", ""),
                    content=raw[1:],
                )
            )
            continue

        m_hdr = re.match(r"^([0-9a-f]{40})\s+\d+\s+(\d+)(?:\s+\d+)?$", raw)
        if m_hdr:
            cur_sha = m_hdr.group(1)
            cur_line = int(m_hdr.group(2))
            commit_meta.setdefault(cur_sha, {})
            continue

        if cur_sha and " " in raw:
            k, v = raw.split(" ", 1)
            if k in ("author", "author-mail", "author-time", "summary"):
                val = v.strip()
                if k == "author-mail":
                    val = val.strip("<>")
                commit_meta[cur_sha][k] = val

    return entries


def git_merge_base(repo_root: Path, base_ref: str, head_ref: str, ctx: "GapContext") -> tuple[Optional[str], Optional[str]]:
    """Return merge-base SHA of `base_ref` and `head_ref`, or an error string."""
    b = validate_git_ref(base_ref)
    h = validate_git_ref(head_ref or "HEAD")
    code, out, err = run_git(["merge-base", b, h], repo_root, ctx)
    if code == 0 and out.strip():
        return out.strip(), None
    return None, f"❌ Could not compute merge-base for {b}..{h}: {err.strip() or 'no common ancestor'}"


def git_diff_java_hunks(
    repo_root: Path,
    base_ref: str,
    head_ref: str,
    ctx: "GapContext",
) -> tuple[dict[str, set[int]], Optional[str], Optional[str]]:
    """Return ({rel_posix: {changed_line_numbers}}, merge_base_sha, error_msg) for `*.java` changes."""
    base_sha, err = git_merge_base(repo_root, base_ref, head_ref, ctx)
    if err or not base_sha:
        return {}, None, err or "❌ Failed to determine merge-base."

    head_valid = validate_git_ref(head_ref or "HEAD")
    code, out, derr = run_git(
        ["diff", "--unified=0", f"{base_sha}...{head_valid}", "--", "*.java"],
        repo_root,
        ctx,
    )
    if code != 0:
        return {}, base_sha, f"❌ git diff failed: {derr.strip() or f'exit {code}'}"

    changed: dict[str, set[int]] = {}
    cur_file = ""
    for line in out.splitlines():
        if line.startswith("+++ b/"):
            cur_file = line[6:].strip()
            changed.setdefault(cur_file, set())
        elif line.startswith("+++ /dev/null"):
            cur_file = ""
        elif line.startswith("@@ ") and cur_file:
            hm = re.search(r"\+(\d+)(?:,(\d+))?", line)
            if hm:
                st = int(hm.group(1))
                cnt = int(hm.group(2)) if hm.group(2) is not None else 1
                if cnt == 0:
                    # Pure deletion at line `st`
                    if st > 0:
                        changed[cur_file].add(st)
                else:
                    for ln in range(st, st + cnt):
                        changed[cur_file].add(ln)
    return changed, base_sha, None


def git_file_churn_90d(repo_root: Path, rel_posix: str, ctx: "GapContext") -> int:
    """Count commits touching `rel_posix` in the last 90 days (0 if git unavailable)."""
    code, out, _ = run_git(
        ["log", "--since=90.days", "--format=%H", "--", rel_posix],
        repo_root,
        ctx,
    )
    if code != 0 or not out.strip():
        return 0
    return len([ln for ln in out.splitlines() if ln.strip()])


def git_head_commit_timestamp(repo_root: Path, ref: str, ctx: "GapContext") -> Optional[int]:
    """Return unix epoch commit timestamp for `ref`, or None."""
    safe_ref = validate_git_ref(ref or "HEAD")
    code, out, _ = run_git(["show", "-s", "--format=%ct", safe_ref], repo_root, ctx)
    if code == 0 and out.strip().isdigit():
        return int(out.strip())
    return None
