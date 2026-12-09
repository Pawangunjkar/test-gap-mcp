"""
Configuration settings and shared runtime context for test-gap-mcp.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from test_gap_mcp.jobs import JobManager


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _parse_allowed_roots(raw: str) -> tuple[Path, ...]:
    if not raw.strip():
        return (Path.cwd().resolve(),)
    roots: list[Path] = []
    for part in raw.split(os.pathsep):
        cleaned = part.strip()
        if not cleaned:
            continue
        expanded = Path(cleaned).expanduser()
        try:
            resolved = expanded.resolve()
        except OSError:
            resolved = expanded.absolute()
        if resolved not in roots:
            roots.append(resolved)
    return tuple(roots) if roots else (Path.cwd().resolve(),)


@dataclass(frozen=True)
class Settings:
    """Environment-driven settings for test-gap-mcp."""

    allowed_roots: tuple[Path, ...]
    work_dir: Path = Path.home() / ".test-gap-mcp" / "work"
    allow_build: bool = False
    maven_offline: bool = False
    maven_args: str = ""
    jacoco_version: str = "0.8.16"
    pit_version: str = "1.30.2"
    pit_junit5_version: str = "1.2.3"
    descartes_version: str = "1.3.4"
    build_timeout: int = 3600
    max_jobs: int = 1
    keep_workcopies: int = 5
    exclude_trivial: bool = True
    min_mutants: int = 2
    report_dir: Path = Path.home() / ".test-gap-mcp" / "reports"
    git_timeout: int = 30
    host: str = "127.0.0.1"
    port: int = 8000
    http_token: str = ""
    java_home: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        base_home = Path.home() / ".test-gap-mcp"
        work_raw = os.environ.get("TESTGAP_WORK_DIR", "").strip()
        report_raw = os.environ.get("TESTGAP_REPORT_DIR", "").strip()
        work_dir = Path(work_raw).expanduser().resolve() if work_raw else (base_home / "work").resolve()
        report_dir = Path(report_raw).expanduser().resolve() if report_raw else (base_home / "reports").resolve()

        return cls(
            allowed_roots=_parse_allowed_roots(os.environ.get("TESTGAP_ALLOWED_ROOTS", "")),
            work_dir=work_dir,
            allow_build=_env_bool("TESTGAP_ALLOW_BUILD", False),
            maven_offline=_env_bool("TESTGAP_MAVEN_OFFLINE", False),
            maven_args=os.environ.get("TESTGAP_MAVEN_ARGS", "").strip(),
            jacoco_version=os.environ.get("TESTGAP_JACOCO_VERSION", "").strip() or "0.8.16",
            pit_version=os.environ.get("TESTGAP_PIT_VERSION", "").strip() or "1.30.2",
            pit_junit5_version=os.environ.get("TESTGAP_PIT_JUNIT5_VERSION", "").strip() or "1.2.3",
            descartes_version=os.environ.get("TESTGAP_DESCARTES_VERSION", "").strip() or "1.3.4",
            build_timeout=_env_int("TESTGAP_BUILD_TIMEOUT", 3600, minimum=1),
            max_jobs=_env_int("TESTGAP_MAX_JOBS", 1, minimum=1),
            keep_workcopies=_env_int("TESTGAP_KEEP_WORKCOPIES", 5, minimum=1),
            exclude_trivial=_env_bool("TESTGAP_EXCLUDE_TRIVIAL", True),
            min_mutants=_env_int("TESTGAP_MIN_MUTANTS", 2, minimum=1),
            report_dir=report_dir,
            git_timeout=_env_int("TESTGAP_GIT_TIMEOUT", 30, minimum=1),
            host=os.environ.get("HOST", "127.0.0.1").strip() or "127.0.0.1",
            port=_env_int("PORT", 8000, minimum=1),
            http_token=os.environ.get("TESTGAP_HTTP_TOKEN", "").strip(),
            java_home=os.environ.get("TESTGAP_JAVA_HOME", "").strip(),
        )


@dataclass
class GapContext:
    """Shared context passed to every tool module."""

    settings: Settings
    source_indexes: dict[str, Any] = field(default_factory=dict)
    report_cache: dict[str, Any] = field(default_factory=dict)
    last_analysis: Optional[dict[str, Any]] = None
    _job_manager: Optional["JobManager"] = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> "GapContext":
        return cls(settings=Settings.from_env())

    @property
    def cache_dir(self) -> Path:
        """Internal cache directory inside TESTGAP_WORK_DIR."""
        cdir = self.settings.work_dir / ".cache"
        cdir.mkdir(parents=True, exist_ok=True)
        return cdir

    def empty_hooks_dir(self) -> Path:
        """Return an empty directory inside work_dir/.cache for disabling repo git hooks."""
        hooks = self.cache_dir / "empty_hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        return hooks

    @property
    def job_manager(self) -> "JobManager":
        if self._job_manager is None or self._job_manager.work_dir != self.settings.work_dir:
            from test_gap_mcp.jobs import JobManager

            self._job_manager = JobManager(
                work_dir=self.settings.work_dir,
                max_jobs=self.settings.max_jobs,
                default_timeout=self.settings.build_timeout,
            )
        return self._job_manager

    def reset_job_manager(self) -> None:
        """Drop cached JobManager (useful in tests when Settings change)."""
        self._job_manager = None
