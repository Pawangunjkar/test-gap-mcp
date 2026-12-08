"""
Path guard, bounded directory walking, safe XML parsing, subprocess sandboxing,
centralized redaction, and output-size clamping.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
Ported from java-incident-triage-mcp.
"""

from __future__ import annotations

import functools
import inspect
import os
import re
import shlex
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

from test_gap_mcp.redact import redact_text

if TYPE_CHECKING:
    from test_gap_mcp.context import GapContext

OUTPUT_CHAR_LIMIT = 40_000
SUBPROCESS_OUTPUT_LIMIT = 8 * 1024 * 1024  # 8 MB
MAX_ARCHIVE_ENTRY_BYTES = 64 * 1024 * 1024  # 64 MB per nested entry
MAX_ARCHIVE_TOTAL_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB total uncompressed budget per call
MAX_WALK_FILES = 200_000

SKIP_DIRS_DEFAULT = frozenset({
    ".git",
    "node_modules",
    "target",
    "build",
    ".gradle",
    ".idea",
    "out",
})

_ALLOWED_EXECUTABLES = frozenset({"git", "mvn", "mvn.cmd", "java"})
_WRAPPER_EXECUTABLES = frozenset({"mvnw", "mvnw.cmd"})
_GIT_REF_RE = re.compile(r"^[A-Za-z0-9._/@^~{}-]{1,200}$")
_MVN_ARTIFACT_RE = re.compile(r"^[A-Za-z0-9._-]+(:[A-Za-z0-9._-]+){0,3}$")
_MVN_ARG_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:=,/\\+@~*-]+$")
_XML_ENTITY_DECL_RE = re.compile(r"<!ENTITY\b", re.IGNORECASE)
_XML_DOCTYPE_DECL_RE = re.compile(r"<!DOCTYPE\b", re.IGNORECASE)


class SafetyError(ValueError):
    """Structured user-facing safety rejection starting with ❌."""


class PathGuardError(SafetyError):
    """Raised when a path violates TESTGAP_ALLOWED_ROOTS or Windows/UNC/NUL safety checks."""


def _clamp(value: int, lo: int, hi: int, default: Optional[int] = None) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        v = default if default is not None else lo
    return max(lo, min(hi, v))


def clamp_output(text: str, limit: int = OUTPUT_CHAR_LIMIT, hint: str = "") -> str:
    """Cap tool output at `limit` characters on a clean line boundary with a clear truncation notice."""
    if len(text) <= limit:
        return text
    note = f"\n\n⚠️ Output truncated at {limit:,} characters (total {len(text):,})."
    if hint:
        note += f" {hint}"
    budget = max(200, limit - len(note))
    cut = text[:budget]
    last_nl = cut.rfind("\n")
    if last_nl > budget // 2:
        cut = cut[:last_nl]
    return cut + note


def _finalize_output(result: Any) -> Any:
    if isinstance(result, str):
        return clamp_output(redact_text(result))
    return result


def _guarded(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap sync or async MCP tool handlers with exception shielding, centralized redaction, and 40 KB cap."""
    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def _async_wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                res = await fn(*args, **kwargs)
            except SafetyError as exc:
                msg = str(exc)
                res = msg if msg.startswith(("❌", "⚠️", "ℹ️")) else f"❌ {msg}"
            except Exception as exc:
                res = f"❌ Unexpected error in {fn.__name__}: {type(exc).__name__}: {exc}"
            return _finalize_output(res)

        return _async_wrapper

    @functools.wraps(fn)
    def _sync_wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            res = fn(*args, **kwargs)
        except SafetyError as exc:
            msg = str(exc)
            res = msg if msg.startswith(("❌", "⚠️", "ℹ️")) else f"❌ {msg}"
        except Exception as exc:
            res = f"❌ Unexpected error in {fn.__name__}: {type(exc).__name__}: {exc}"
        return _finalize_output(res)

    return _sync_wrapper


def _is_unc_path(raw: str) -> bool:
    return raw.startswith(("\\\\", "//")) and not raw.startswith(("\\\\.\\", "\\\\?\\"))


def resolve_allowed(raw_path: str | Path, allowed_roots: tuple[Path, ...]) -> Path:
    """Resolve `raw_path` and verify it lies inside `allowed_roots`."""
    raw_str = str(raw_path).strip()
    if not raw_str:
        raise PathGuardError("❌ Empty file path.")
    if "\x00" in raw_str:
        raise PathGuardError("❌ Invalid path containing NUL byte.")
    if raw_str.startswith(("\\\\.\\", "\\\\?\\")):
        raise PathGuardError(f"❌ Device paths are not allowed: {raw_str}")

    if _is_unc_path(raw_str):
        unc_allowed = any(_is_unc_path(str(r)) for r in allowed_roots)
        if not unc_allowed:
            raise PathGuardError(f"❌ UNC path rejected because no UNC root is in TESTGAP_ALLOWED_ROOTS: {raw_str}")

    try:
        expanded = Path(raw_str).expanduser()
        resolved = expanded.resolve()
    except OSError as exc:
        raise PathGuardError(f"❌ Could not resolve path {raw_str!r}: {exc}") from exc

    resolved_roots = [r.resolve() for r in allowed_roots]
    for root in resolved_roots:
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue

    roots_display = ", ".join(str(r) for r in resolved_roots)
    raise PathGuardError(
        f"❌ Path '{resolved}' is outside TESTGAP_ALLOWED_ROOTS ({roots_display}). "
        "Add its parent folder to TESTGAP_ALLOWED_ROOTS to allow reading it."
    )


def _is_within_any_root(candidate: Path, resolved_roots: list[Path]) -> bool:
    try:
        res = candidate.resolve()
    except OSError:
        return False
    for root in resolved_roots:
        try:
            res.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def walk_allowed(
    root: Path,
    allowed_roots: tuple[Path, ...],
    *,
    include_build_dirs: bool = False,
    max_files: int = MAX_WALK_FILES,
) -> tuple[list[Path], bool]:
    """Bounded directory walk that skips VCS/build dirs and refuses symlink/junction escapes."""
    safe_root = resolve_allowed(root, allowed_roots)
    resolved_roots = [r.resolve() for r in allowed_roots]
    skip_dirs = {".git", "node_modules", ".gradle", ".idea"} if include_build_dirs else set(SKIP_DIRS_DEFAULT)
    is_junction = getattr(os.path, "isjunction", lambda _p: False)

    collected: list[Path] = []
    hit_limit = False

    for dirpath, dirnames, filenames in os.walk(safe_root, followlinks=False):
        cur_dir = Path(dirpath)
        if not _is_within_any_root(cur_dir, resolved_roots):
            dirnames[:] = []
            continue

        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in skip_dirs:
                continue
            dpath = cur_dir / d
            if dpath.is_symlink() or is_junction(str(dpath)):
                if not _is_within_any_root(dpath, resolved_roots):
                    continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            fpath = cur_dir / fname
            if fpath.is_symlink() and not _is_within_any_root(fpath, resolved_roots):
                continue
            collected.append(fpath)
            if len(collected) >= max_files:
                hit_limit = True
                return collected, hit_limit

    return collected, hit_limit


def is_safe_zip_entry(name: str) -> bool:
    """Reject archive entry paths with traversal (`..`), absolute paths, or Windows drive letters."""
    if not name or "\x00" in name:
        return False
    norm = name.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        return False
    parts = [p for p in norm.split("/") if p]
    return ".." not in parts


def parse_xml_safe(path: Path, *, allow_entity_free_doctype: bool = True) -> ET.Element:
    """Parse an XML file, rejecting any `<!ENTITY` declarations (and optionally all DOCTYPEs).

    JaCoCo's `jacoco.xml` includes `<!DOCTYPE report PUBLIC ... "report.dtd">` without entities,
    and ElementTree does not load external DTDs.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    if _XML_ENTITY_DECL_RE.search(text):
        raise SafetyError(f"❌ Refusing XML file with <!ENTITY declaration: {path}")
    if not allow_entity_free_doctype and _XML_DOCTYPE_DECL_RE.search(text):
        raise SafetyError(f"❌ Refusing XML file with <!DOCTYPE declaration: {path}")
    return ET.fromstring(text)


def validate_git_ref(ref: str) -> str:
    """Validate a git ref/revision against an allowlist regex and disallow leading '-'."""
    cleaned = ref.strip()
    if not cleaned:
        raise SafetyError("❌ Empty git ref.")
    if cleaned.startswith("-"):
        raise SafetyError(f"❌ Invalid git ref (cannot start with '-'): {cleaned!r}")
    if not _GIT_REF_RE.fullmatch(cleaned):
        raise SafetyError(f"❌ Invalid git ref characters: {cleaned!r}")
    return cleaned


def validate_maven_artifact(artifact: str) -> str:
    """Validate a Maven artifact filter (`artifactId` or `groupId:artifactId`)."""
    cleaned = artifact.strip()
    if not cleaned or not _MVN_ARTIFACT_RE.fullmatch(cleaned):
        raise SafetyError(
            f"❌ Invalid artifact coordinate {artifact!r}. Expected 'artifactId' or 'groupId:artifactId'."
        )
    return cleaned


def validate_maven_args(raw_args: str) -> list[str]:
    """Parse and validate `TESTGAP_MAVEN_ARGS` into safe Maven CLI tokens."""
    cleaned = (raw_args or "").strip()
    if not cleaned:
        return []
    if "\x00" in cleaned or "\n" in cleaned or "\r" in cleaned:
        raise SafetyError("❌ Invalid TESTGAP_MAVEN_ARGS containing control characters.")
    try:
        tokens = shlex.split(cleaned, posix=(os.name != "nt"))
    except ValueError as exc:
        raise SafetyError(f"❌ Could not parse TESTGAP_MAVEN_ARGS: {exc}") from exc
    for tok in tokens:
        if not _MVN_ARG_TOKEN_RE.fullmatch(tok):
            raise SafetyError(f"❌ Disallowed characters in TESTGAP_MAVEN_ARGS token: {tok!r}")
    return tokens


def _normalize_exe_name(exe: str) -> str:
    base = os.path.basename(exe).lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base


def _truncate_output(text: str, limit: int = SUBPROCESS_OUTPUT_LIMIT) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated at {limit:,} chars]"


def resolve_maven_executable(cwd: Path, *, allow_mvnw: bool = False) -> Optional[str]:
    """Return path to project `mvnw`/`mvnw.cmd` (only when `allow_mvnw` is True) or system `mvn`/`mvn.cmd`."""
    if allow_mvnw:
        wrapper_names = ("mvnw.cmd", "mvnw") if os.name == "nt" else ("mvnw",)
        for wname in wrapper_names:
            cand = cwd / wname
            if cand.is_file():
                return str(cand.resolve())
    return shutil.which("mvn.cmd") if os.name == "nt" else (shutil.which("mvn") or shutil.which("mvn.cmd"))


def run_tool(
    args: list[str],
    cwd: Path,
    timeout: int = 30,
    extra_env: Optional[dict[str, str]] = None,
    *,
    allow_mvnw: bool = False,
) -> tuple[int, str, str]:
    """Run an allowlisted external executable without a shell and with bounded UTF-8 output."""
    if not args:
        raise SafetyError("❌ No executable specified.")
    exe_key = _normalize_exe_name(args[0])
    if exe_key in _WRAPPER_EXECUTABLES:
        if not allow_mvnw:
            raise SafetyError("❌ Maven wrapper `mvnw` is only allowed when TESTGAP_ALLOW_BUILD=true.")
        cand = Path(args[0])
        if not cand.is_absolute():
            cand = cwd / args[0]
        try:
            resolved_cand = cand.resolve()
            resolved_cand.relative_to(cwd.resolve())
        except Exception as exc:
            raise SafetyError(f"❌ Maven wrapper must live inside the workcopy directory: {args[0]}") from exc
        if not resolved_cand.is_file():
            return 127, "", f"{args[0]} not found in {cwd}"
        resolved_exe = str(resolved_cand)
    elif exe_key in _ALLOWED_EXECUTABLES:
        resolved_exe = shutil.which(args[0])
        if not resolved_exe and exe_key == "mvn":
            resolved_exe = shutil.which("mvn.cmd")
        if not resolved_exe:
            return 127, "", f"{args[0]} not found on PATH"
    else:
        raise SafetyError(f"❌ Executable {args[0]!r} is not on the allowlist ({sorted(_ALLOWED_EXECUTABLES)}).")

    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)

    try:
        proc = subprocess.run(
            [resolved_exe, *args[1:]],
            cwd=str(cwd),
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1, int(timeout)),
            env=env,
        )
        return proc.returncode, _truncate_output(proc.stdout or ""), _truncate_output(proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return 124, _truncate_output(out), f"Command timed out after {timeout}s\n{_truncate_output(err)}".strip()
    except OSError as exc:
        return 126, "", f"Failed to execute {args[0]}: {exc}"


def run_git(
    subargs: list[str],
    repo_root: Path,
    ctx: "GapContext",
    timeout: Optional[int] = None,
) -> tuple[int, str, str]:
    """Run read-only git commands with fsmonitor/hooks/ext-diff/textconv disabled."""
    if not subargs:
        raise SafetyError("❌ Empty git command.")
    subcmd = subargs[0]
    if subcmd not in {"rev-parse", "show", "blame", "log", "diff", "ls-files", "cat-file", "tag", "merge-base"}:
        raise SafetyError(f"❌ Git subcommand {subcmd!r} is disabled (read-only operations only).")

    safe_root = resolve_allowed(repo_root, ctx.settings.allowed_roots)
    hooks_dir = str(ctx.empty_hooks_dir())
    hardened_subargs = list(subargs)
    if subcmd == "blame" and "--no-textconv" not in hardened_subargs:
        hardened_subargs.insert(1, "--no-textconv")
    elif subcmd in {"log", "show", "diff"}:
        extra: list[str] = []
        if "--no-ext-diff" not in hardened_subargs:
            extra.append("--no-ext-diff")
        if "--no-textconv" not in hardened_subargs:
            extra.append("--no-textconv")
        hardened_subargs[1:1] = extra

    full_args = [
        "git",
        "--no-pager",
        "-c",
        "core.fsmonitor=false",
        "-c",
        f"core.hooksPath={hooks_dir}",
        *hardened_subargs,
    ]
    git_env = {
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
    }
    return run_tool(
        full_args,
        cwd=safe_root,
        timeout=timeout or ctx.settings.git_timeout,
        extra_env=git_env,
    )
