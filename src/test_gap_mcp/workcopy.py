"""
Safe repository workcopy creation, symlink/junction containment, size/file caps,
marker verification, and retention cleanup inside TESTGAP_WORK_DIR.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from test_gap_mcp.safety import SafetyError, resolve_allowed

if TYPE_CHECKING:
    from test_gap_mcp.context import GapContext

WORKCOPY_MARKER = ".test-gap-workcopy"
MAX_WORKCOPY_FILES = 50_000
MAX_WORKCOPY_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB

SKIP_WORKCOPY_DIRS = frozenset({
    ".git",
    "target",
    "build",
    ".idea",
    "node_modules",
    ".gradle",
})


def _is_within_root(candidate: Path, root: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def create_workcopy(repo_path: str | Path, job_id: str, ctx: "GapContext") -> Path:
    """Copy `repo_path` into `TESTGAP_WORK_DIR/<job_id>/repo` safely.

    Skips `.git`, `target`, `build`, `.idea`, `node_modules`, `.gradle`, keeps `.mvn/wrapper`,
    never follows symlinks/junctions out of the repo, enforces 50k files / 2 GB limits,
    and writes `.test-gap-workcopy`.
    """
    src_root = resolve_allowed(repo_path, ctx.settings.allowed_roots)
    if not src_root.is_dir():
        raise SafetyError(f"❌ Repository path is not a directory: {src_root}")

    work_dir = ctx.settings.work_dir
    work_dir.mkdir(parents=True, exist_ok=True)
    job_dir = work_dir / job_id
    dest_root = job_dir / "repo"
    if dest_root.exists():
        raise SafetyError(f"❌ Workcopy destination already exists: {dest_root}")

    is_junction = getattr(os.path, "isjunction", lambda _p: False)
    file_count = 0
    total_bytes = 0
    files_to_copy: list[tuple[Path, Path]] = []
    empty_dirs: list[Path] = []

    for dirpath, dirnames, filenames in os.walk(src_root, followlinks=False):
        cur_dir = Path(dirpath)
        if not _is_within_root(cur_dir, src_root):
            dirnames[:] = []
            continue

        rel_dir = cur_dir.relative_to(src_root)
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in SKIP_WORKCOPY_DIRS:
                continue
            dpath = cur_dir / d
            if dpath.is_symlink() or is_junction(str(dpath)):
                if not _is_within_root(dpath, src_root):
                    raise SafetyError(
                        f"❌ Refusing to copy repository: symlink/junction '{dpath}' points outside '{src_root}'."
                    )
                continue  # skip intra-repo dir symlinks rather than duplicating/looping
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        if not filenames and not kept_dirs:
            empty_dirs.append(dest_root / rel_dir)

        for fname in sorted(filenames):
            fpath = cur_dir / fname
            if fpath.is_symlink():
                if not _is_within_root(fpath, src_root):
                    raise SafetyError(
                        f"❌ Refusing to copy repository: symlink '{fpath}' points outside '{src_root}'."
                    )
                continue
            try:
                fsize = fpath.stat().st_size
            except OSError as exc:
                raise SafetyError(f"❌ Cannot stat '{fpath}': {exc}") from exc

            file_count += 1
            total_bytes += fsize
            if file_count > MAX_WORKCOPY_FILES:
                raise SafetyError(
                    f"❌ Repository exceeds {MAX_WORKCOPY_FILES:,} file limit for workcopy; pass module= or clean build artifacts."
                )
            if total_bytes > MAX_WORKCOPY_BYTES:
                raise SafetyError(
                    "❌ Repository exceeds 2 GB workcopy size limit; exclude large data directories or specify a module."
                )
            files_to_copy.append((fpath, dest_root / rel_dir / fname))

    try:
        dest_root.mkdir(parents=True, exist_ok=True)
        for ed in empty_dirs:
            ed.mkdir(parents=True, exist_ok=True)
        for src_f, dst_f in files_to_copy:
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_f, dst_f)

        marker = dest_root / WORKCOPY_MARKER
        marker_payload = {
            "job_id": job_id,
            "source_repo": str(src_root),
            "created_utc": datetime.now(tz=timezone.utc).isoformat(),
            "files": file_count,
            "bytes": total_bytes,
        }
        marker.write_text(json.dumps(marker_payload, indent=2), encoding="utf-8")
    except Exception:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise

    return dest_root


def cleanup_old_workcopies(work_dir: Path, keep: int) -> list[Path]:
    """Delete older marked workcopy job directories beyond `keep` newest."""
    if not work_dir.is_dir():
        return []
    keep_n = max(1, int(keep))
    marked: list[tuple[float, Path]] = []
    for child in work_dir.iterdir():
        if not child.is_dir() or child.name.startswith("."):
            continue
        marker = child / "repo" / WORKCOPY_MARKER
        if not marker.is_file():
            continue
        try:
            mtime = marker.stat().st_mtime
        except OSError:
            mtime = 0.0
        marked.append((mtime, child))

    marked.sort(key=lambda item: item[0], reverse=True)
    deleted: list[Path] = []
    for _, old_dir in marked[keep_n:]:
        try:
            shutil.rmtree(old_dir)
            deleted.append(old_dir)
        except OSError:
            pass
    return deleted
