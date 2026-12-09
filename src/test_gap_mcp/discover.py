"""
Discover JaCoCo, PIT, Descartes, and Surefire/Failsafe reports per module,
pick newest per module (never double-counting aggregate + module reports),
check TESTGAP_WORK_DIR job outputs, and detect stale reports.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from test_gap_mcp.project import ModuleInfo, ProjectStructure, inspect_project
from test_gap_mcp.workcopy import WORKCOPY_MARKER

if TYPE_CHECKING:
    from test_gap_mcp.context import GapContext


def format_age(mtime: float, now: Optional[float] = None) -> str:
    """Format file age like `12 min old` or `2 h old`."""
    cur = now if now is not None else datetime.now(tz=timezone.utc).timestamp()
    delta = max(0.0, cur - mtime)
    if delta < 90:
        return "just now"
    mins = int(delta // 60)
    if mins < 90:
        return f"{mins} min old"
    hrs = int(round(delta / 3600.0))
    if hrs < 48:
        return f"{hrs} h old"
    days = int(round(delta / 86400.0))
    return f"{days} d old"


def format_delta(seconds: float) -> str:
    """Format positive delta like `2 h newer` or `15 min newer`."""
    s = max(1.0, seconds)
    if s < 90:
        return f"{int(s)} s newer"
    mins = int(round(s / 60.0))
    if mins < 90:
        return f"{mins} min newer"
    hrs = int(round(s / 3600.0))
    if hrs < 48:
        return f"{hrs} h newer"
    days = int(round(s / 86400.0))
    return f"{days} d newer"


@dataclass
class StalenessInfo:
    stale: bool
    newer_count: int = 0
    newest_file: str = ""
    delta_label: str = ""
    warning: str = ""


@dataclass
class SelectedReport:
    kind: str  # "jacoco" | "pit" | "descartes" | "surefire"
    module: str
    path: Path
    mtime: float
    from_workcopy: bool = False
    is_aggregate: bool = False
    older: list[Path] = field(default_factory=list)
    staleness: StalenessInfo = field(default_factory=lambda: StalenessInfo(stale=False))


@dataclass
class ModuleReports:
    module: ModuleInfo
    jacoco: Optional[SelectedReport] = None
    pit: Optional[SelectedReport] = None
    descartes: Optional[SelectedReport] = None
    surefire_files: list[Path] = field(default_factory=list)
    surefire_mtime: float = 0.0
    surefire_from_workcopy: bool = False
    surefire_staleness: StalenessInfo = field(default_factory=lambda: StalenessInfo(stale=False))


@dataclass
class DiscoveredReports:
    project: ProjectStructure
    modules: list[ModuleReports] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def any_stale(self) -> bool:
        for mr in self.modules:
            if mr.jacoco and mr.jacoco.staleness.stale:
                return True
            if mr.pit and mr.pit.staleness.stale:
                return True
        return False


def _matching_workcopies(repo_root: Path, ctx: "GapContext") -> list[Path]:
    """Return workcopy repo directories in TESTGAP_WORK_DIR whose marker points to `repo_root`."""
    wdir = ctx.settings.work_dir
    if not wdir.is_dir():
        return []
    resolved_target = str(repo_root.resolve())
    matches: list[tuple[float, Path]] = []
    for child in wdir.iterdir():
        if not child.is_dir() or child.name.startswith("."):
            continue
        wc_repo = child / "repo"
        marker = wc_repo / WORKCOPY_MARKER
        if not marker.is_file():
            continue
        try:
            meta = json.loads(marker.read_text(encoding="utf-8", errors="replace"))
            src = str(Path(meta.get("source_repo", "")).resolve())
            if src == resolved_target:
                matches.append((marker.stat().st_mtime, wc_repo))
        except Exception:
            continue
    matches.sort(key=lambda item: item[0], reverse=True)
    return [p for _, p in matches]


def _jacoco_candidates(mod_root: Path) -> list[tuple[Path, bool]]:
    """Return `(path, is_aggregate)` JaCoCo XML candidates for a module directory."""
    cands: list[tuple[Path, bool]] = []
    direct = [
        (mod_root / "target" / "site" / "jacoco" / "jacoco.xml", False),
        (mod_root / "target" / "site" / "jacoco-it" / "jacoco.xml", False),
        (mod_root / "build" / "reports" / "jacoco" / "test" / "jacocoTestReport.xml", False),
    ]
    for p, agg in direct:
        if p.is_file():
            cands.append((p, agg))

    gradle_jacoco = mod_root / "build" / "reports" / "jacoco"
    if gradle_jacoco.is_dir():
        for p in sorted(gradle_jacoco.rglob("jacoco*.xml")):
            if p.is_file() and all(existing != p for existing, _ in cands):
                cands.append((p, False))

    agg_p = mod_root / "target" / "site" / "jacoco-aggregate" / "jacoco.xml"
    if agg_p.is_file():
        cands.append((agg_p, True))
    return cands


def _pit_candidates(mod_root: Path) -> list[Path]:
    """Return PIT `mutations.xml` candidates (flat or timestamped folders) for a module directory."""
    cands: list[Path] = []
    for base in (mod_root / "target" / "pit-reports", mod_root / "build" / "reports" / "pitest"):
        if not base.is_dir():
            continue
        flat = base / "mutations.xml"
        if flat.is_file():
            cands.append(flat)
        for sub in sorted(base.iterdir()):
            if sub.is_dir():
                ts_xml = sub / "mutations.xml"
                if ts_xml.is_file():
                    cands.append(ts_xml)
    return cands


def _surefire_candidates(mod_root: Path) -> list[Path]:
    files: list[Path] = []
    for base in (
        mod_root / "target" / "surefire-reports",
        mod_root / "target" / "failsafe-reports",
        mod_root / "build" / "test-results" / "test",
    ):
        if base.is_dir():
            files.extend(sorted(p for p in base.glob("TEST-*.xml") if p.is_file()))
    return files


def check_staleness(
    report_path: Path,
    report_mtime: float,
    mod: ModuleInfo,
    *,
    reference_ts: Optional[float] = None,
) -> StalenessInfo:
    """Compare report mtime against `.java`/`.kt` sources in `mod` (or `reference_ts` if given)."""
    newer_files: list[tuple[float, str]] = []
    for root in (*mod.main_roots, *mod.test_roots):
        if not root.is_dir():
            continue
        for src in root.rglob("*"):
            if src.suffix.lower() not in (".java", ".kt"):
                continue
            try:
                mt = src.stat().st_mtime
            except OSError:
                continue
            effective_mt = reference_ts if (reference_ts is not None and mt > reference_ts) else mt
            if effective_mt > report_mtime + 1.0:
                newer_files.append((effective_mt, src.name))

    if not newer_files:
        return StalenessInfo(stale=False)

    newer_files.sort(key=lambda item: item[0], reverse=True)
    newest_mt, newest_name = newer_files[0]
    delta_label = format_delta(newest_mt - report_mtime)
    count = len(newer_files)
    noun = "changed source file" if count == 1 else "changed source files"
    warning = f"⚠️ {report_path.name} is older than {count} {noun} (newest: {newest_name}, {delta_label})"
    return StalenessInfo(
        stale=True,
        newer_count=count,
        newest_file=newest_name,
        delta_label=delta_label,
        warning=warning,
    )


def discover_reports(
    repo_path: str | Path,
    ctx: "GapContext",
    *,
    module_filter: str = "",
    coverage_override: str = "",
    mutations_override: str = "",
    reference_ts: Optional[float] = None,
) -> DiscoveredReports:
    """Discover newest JaCoCo, PIT, Descartes, and Surefire reports per module."""
    project = inspect_project(repo_path, ctx)
    workcopies = _matching_workcopies(project.repo_root, ctx)
    mod_filter_low = module_filter.strip().lower()

    discovered = DiscoveredReports(project=project)

    # Check root aggregate JaCoCo only if needed as fallback
    root_agg_cands: list[tuple[float, Path, bool]] = []
    for base, is_wc in [(project.repo_root, False), *[(wc, True) for wc in workcopies]]:
        agg = base / "target" / "site" / "jacoco-aggregate" / "jacoco.xml"
        if agg.is_file():
            root_agg_cands.append((agg.stat().st_mtime, agg, is_wc))
    root_agg_cands.sort(key=lambda x: x[0], reverse=True)

    for mod in project.modules:
        if mod_filter_low and mod.name.lower() != mod_filter_low and mod.rel_path.lower() != mod_filter_low:
            continue

        mr = ModuleReports(module=mod)

        # Roots to check: repo module root + any matching workcopy module root
        search_roots: list[tuple[Path, bool]] = [(mod.root, False)]
        for wc in workcopies:
            wc_mod = wc if mod.rel_path == "." else (wc / mod.rel_path)
            if wc_mod.is_dir():
                search_roots.append((wc_mod, True))

        # 1. JaCoCo (newest non-aggregate wins; aggregate only if no module report exists)
        if coverage_override.strip():
            cov_p = Path(coverage_override).expanduser().resolve()
            if cov_p.is_file():
                mt = cov_p.stat().st_mtime
                mr.jacoco = SelectedReport(
                    kind="jacoco",
                    module=mod.name,
                    path=cov_p,
                    mtime=mt,
                    staleness=check_staleness(cov_p, mt, mod, reference_ts=reference_ts),
                )
        else:
            non_agg: list[tuple[float, Path, bool]] = []
            agg_only: list[tuple[float, Path, bool]] = []
            for sr, is_wc in search_roots:
                for cand, is_agg in _jacoco_candidates(sr):
                    mt = cand.stat().st_mtime
                    if is_agg:
                        agg_only.append((mt, cand, is_wc))
                    else:
                        non_agg.append((mt, cand, is_wc))
            chosen_jac = max(non_agg, key=lambda x: x[0]) if non_agg else (max(agg_only, key=lambda x: x[0]) if agg_only else None)
            if chosen_jac:
                mt, cand, is_wc = chosen_jac
                mr.jacoco = SelectedReport(
                    kind="jacoco",
                    module=mod.name,
                    path=cand,
                    mtime=mt,
                    from_workcopy=is_wc,
                    is_aggregate=not bool(non_agg),
                    staleness=check_staleness(cand, mt, mod, reference_ts=reference_ts),
                )

        # 2. PIT & Descartes (newest mutations.xml wins)
        if mutations_override.strip():
            mut_p = Path(mutations_override).expanduser().resolve()
            if mut_p.is_file():
                mt = mut_p.stat().st_mtime
                mr.pit = SelectedReport(
                    kind="pit",
                    module=mod.name,
                    path=mut_p,
                    mtime=mt,
                    staleness=check_staleness(mut_p, mt, mod, reference_ts=reference_ts),
                )
                desc_p = mut_p.parent / "methods.json"
                if desc_p.is_file():
                    dmt = desc_p.stat().st_mtime
                    mr.descartes = SelectedReport(
                        kind="descartes",
                        module=mod.name,
                        path=desc_p,
                        mtime=dmt,
                        staleness=check_staleness(desc_p, dmt, mod, reference_ts=reference_ts),
                    )
        else:
            pit_cands: list[tuple[float, Path, bool]] = []
            for sr, is_wc in search_roots:
                for cand in _pit_candidates(sr):
                    pit_cands.append((cand.stat().st_mtime, cand, is_wc))
            if pit_cands:
                pit_cands.sort(key=lambda x: x[0], reverse=True)
                mt, cand, is_wc = pit_cands[0]
                mr.pit = SelectedReport(
                    kind="pit",
                    module=mod.name,
                    path=cand,
                    mtime=mt,
                    from_workcopy=is_wc,
                    older=[c for _, c, _ in pit_cands[1:]],
                    staleness=check_staleness(cand, mt, mod, reference_ts=reference_ts),
                )
                desc_cand = cand.parent / "methods.json"
                if desc_cand.is_file():
                    dmt = desc_cand.stat().st_mtime
                    mr.descartes = SelectedReport(
                        kind="descartes",
                        module=mod.name,
                        path=desc_cand,
                        mtime=dmt,
                        from_workcopy=is_wc,
                        staleness=check_staleness(desc_cand, dmt, mod, reference_ts=reference_ts),
                    )

        # 3. Surefire / Failsafe
        sf_sets: list[tuple[float, list[Path], bool]] = []
        for sr, is_wc in search_roots:
            sfs = _surefire_candidates(sr)
            if sfs:
                newest_sf = max(p.stat().st_mtime for p in sfs)
                sf_sets.append((newest_sf, sfs, is_wc))
        if sf_sets:
            newest_sf, sfs, is_wc = max(sf_sets, key=lambda x: x[0])
            mr.surefire_files = sfs
            mr.surefire_mtime = newest_sf
            mr.surefire_from_workcopy = is_wc
            mr.surefire_staleness = check_staleness(sfs[0], newest_sf, mod, reference_ts=reference_ts)

        discovered.modules.append(mr)

    # Fallback: root aggregate JaCoCo only for modules missing their own JaCoCo report
    if root_agg_cands and not coverage_override.strip():
        missing_jac = [mr for mr in discovered.modules if mr.jacoco is None]
        if missing_jac and len(missing_jac) == len(discovered.modules):
            mt, agg_path, is_wc = root_agg_cands[0]
            for mr in missing_jac:
                mr.jacoco = SelectedReport(
                    kind="jacoco",
                    module=mr.module.name,
                    path=agg_path,
                    mtime=mt,
                    from_workcopy=is_wc,
                    is_aggregate=True,
                    staleness=check_staleness(agg_path, mt, mr.module, reference_ts=reference_ts),
                )
        elif missing_jac and root_agg_cands:
            discovered.notes.append(
                "ℹ️ Aggregate JaCoCo report skipped because module-level jacoco.xml reports were found (avoiding double count)."
            )

    return discovered
