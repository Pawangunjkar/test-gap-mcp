"""
Gap detection, trivial-method filtering, git churn & visibility scoring,
and risk ranking (G1–G4) combining JaCoCo, PIT, Descartes, and test scan.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from test_gap_mcp.discover import DiscoveredReports, ModuleReports, discover_reports, format_age
from test_gap_mcp.git_tools import detect_git_root, git_file_churn_90d
from test_gap_mcp.jacoco import Counter, JacocoMethod, JacocoReport, LineCoverage, parse_jacoco_xml
from test_gap_mcp.mutators import describe_mutant
from test_gap_mcp.pit import (
    load_pit_merged,
    DescartesMethod,
    DescartesReport,
    PitMutant,
    PitReport,
    format_pit_test_name,
    parse_descartes_json,
    parse_pit_xml,
)
from test_gap_mcp.project import ModuleInfo
from test_gap_mcp.source_map import SourceIndex, build_source_index, resolve_class_files, strip_comments_and_strings
from test_gap_mcp.surefire import SurefireSummary, parse_surefire_files
from test_gap_mcp.testscan import TestMethodScan, TestScanSummary, scan_repo_tests

if TYPE_CHECKING:
    from test_gap_mcp.context import GapContext

_RECORD_DECL_RE = re.compile(r"\brecord\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)")
_PUBLIC_TYPE_RE = re.compile(r"\bpublic\s+(?:abstract\s+|final\s+|sealed\s+|non-sealed\s+)*(?:class|record|enum|interface)\s+([A-Za-z_][A-Za-z0-9_]*)\b")
_GETTER_BODY_RE = re.compile(r"^\{\s*return\s+(?:this\.)?[A-Za-z_][A-Za-z0-9_]*\s*;\s*\}$")
_SETTER_BODY_RE = re.compile(r"^\{\s*(?:this\.)?[A-Za-z_][A-Za-z0-9_]*\s*=\s*[A-Za-z_][A-Za-z0-9_]*\s*;\s*\}$")
_TRIVIAL_OBJECT_METHODS = frozenset({"equals", "hashCode", "toString"})


@dataclass
class SourceInspection:
    lines: list[str]
    is_public_class: bool
    is_generated_class: bool
    record_accessors: set[str]


def _inspect_source_file(path: Path) -> SourceInspection:
    raw = path.read_text(encoding="utf-8", errors="replace")
    lines = raw.splitlines()
    stripped = strip_comments_and_strings(raw)
    is_pub = bool(_PUBLIC_TYPE_RE.search(stripped))
    is_gen = "@Generated" in raw
    rec_accessors: set[str] = set()
    for rm in _RECORD_DECL_RE.finditer(stripped):
        params_txt = rm.group(2).strip()
        if params_txt:
            for part in params_txt.split(","):
                tokens = part.strip().split()
                if tokens:
                    rec_accessors.add(tokens[-1])
    return SourceInspection(
        lines=lines,
        is_public_class=is_pub,
        is_generated_class=is_gen,
        record_accessors=rec_accessors,
    )


def _extract_method_snippet_body(src_lines: list[str], first_line: int, end_line: int) -> tuple[str, str]:
    """Return `(header_plus_body_raw, body_only_collapsed)` for lines around `[first_line, end_line]`."""
    if not src_lines or first_line <= 0:
        return "", ""
    # JaCoCo's `line` attribute points to the first executable line inside the method (or signature for constructors).
    start_idx = max(0, first_line - 3)
    stop_idx = min(len(src_lines), max(first_line, end_line) + 2)
    block = "\n".join(src_lines[start_idx:stop_idx])
    # Extract header from a couple lines above first_line up to `{`
    sig_window = "\n".join(src_lines[max(0, first_line - 4) : min(len(src_lines), first_line + 1)])
    # Extract `{ ... }` body spanning around first_line..end_line
    body_start = max(0, first_line - 2)
    brace_depth = 0
    started = False
    collected: list[str] = []
    for ln in src_lines[body_start : min(len(src_lines), max(first_line, end_line) + 4)]:
        for ch in ln:
            if ch == "{":
                brace_depth += 1
                started = True
            if started:
                collected.append(ch)
            if ch == "}":
                brace_depth -= 1
                if started and brace_depth <= 0:
                    body_txt = re.sub(r"\s+", " ", "".join(collected)).strip()
                    return sig_window, body_txt
    return sig_window, re.sub(r"\s+", " ", block).strip()


def is_trivial_method(
    jm: Optional[JacocoMethod],
    class_fqcn: str,
    method_name: str,
    method_desc: str,
    src_info: Optional[SourceInspection],
    first_line: int,
    end_line: int,
) -> bool:
    """Return True for getters/setters, equals/hashCode/toString, record accessors, @Generated, and default ctors."""
    if method_name in _TRIVIAL_OBJECT_METHODS:
        return True
    if method_name == "<clinit>":
        return True
    if method_name == "<init>":
        # Empty/default no-arg constructor or trivial 1-line constructor with 0 branches
        if method_desc == "()V" and (jm is None or jm.branches.total == 0):
            return True
        if jm is not None and jm.branches.total == 0 and jm.lines.total <= 2:
            return True
    if src_info is not None:
        if src_info.is_generated_class:
            return True
        if method_name in src_info.record_accessors and method_desc.startswith("()"):
            return True
        sig_win, body_txt = _extract_method_snippet_body(src_info.lines, first_line, end_line)
        if "@Generated" in sig_win:
            return True
        if (method_name.startswith(("get", "is")) and method_desc.startswith("()")) and _GETTER_BODY_RE.match(body_txt):
            return True
        if method_name.startswith("set") and method_desc.endswith(")V") and _SETTER_BODY_RE.match(body_txt):
            return True
    return False


def _is_public_method(src_info: Optional[SourceInspection], method_name: str, first_line: int) -> bool:
    if src_info is None or not src_info.is_public_class:
        return False
    lo = max(0, first_line - 5)
    hi = min(len(src_info.lines), first_line + 1)
    window = " ".join(src_info.lines[lo:hi])
    target = src_info.lines[0] if method_name == "<init>" else method_name
    return bool(re.search(rf"\bpublic\b[^{{;]*\b{re.escape(target)}\s*\(", window))


@dataclass
class MethodGap:
    module: str
    class_fqcn: str
    method_name: str
    method_desc: str
    signature: str
    source_file: Optional[Path]
    first_line: int
    end_line: int
    kind: str               # "G1" | "G2" | "G3"
    line_cov_pct: float
    lines_covered: int
    lines_total: int
    complexity: int
    crap_score: float
    mutants_total: int
    mutants_covered: int
    mutants_detected: int
    mutants_survived: int
    mutants_no_coverage: int
    risk_score: float
    kind_weight: float
    unchecked_fraction: float
    churn_factor: float
    visibility_factor: float
    authority: str          # "Descartes pseudo-tested" | "inferred from PIT mutants" | "coverage only"
    surviving_details: list[tuple[int, str, str]] = field(default_factory=list)  # (line, plain_meaning, test_idea)
    ran_by_tests: list[str] = field(default_factory=list)
    ran_by_source: str = ""  # "matrix" | "static scan" | ""
    weak_test_notes: list[str] = field(default_factory=list)


@dataclass
class GapAnalysis:
    repo_root: Path
    discovered: DiscoveredReports
    index: SourceIndex
    test_scan: TestScanSummary
    surefire: SurefireSummary
    has_jacoco: bool
    has_pit: bool
    has_descartes: bool
    has_matrix: bool
    overall_line_cov_pct: Optional[float]
    overall_lines_covered: int
    overall_lines_total: int
    overall_test_strength_pct: Optional[float]
    overall_mutants_detected: int
    overall_mutants_covered: int
    gaps: list[MethodGap] = field(default_factory=list)
    fully_checked: list[str] = field(default_factory=list)
    trivial_excluded: int = 0
    warnings: list[str] = field(default_factory=list)


def _match_test_smells_for_tests(test_names: list[str], test_scan: TestScanSummary) -> list[str]:
    notes: list[str] = []
    by_qname = {tm.qualified_name: tm for tm in test_scan.methods}
    for tn in test_names:
        tm = by_qname.get(tn)
        if tm is None:
            continue
        for kind, msg, _ in tm.smells:
            if kind in ("weak_only", "no_assertion", "always_passes", "swallowed_exception"):
                if msg not in notes:
                    notes.append(msg)
    return notes


def analyze_gaps(
    repo_path: str | Path,
    ctx: "GapContext",
    *,
    coverage: str = "",
    mutations: str = "",
    module: str = "",
    min_complexity: int = 3,
    min_crap: float = 30.0,
    reference_ts: Optional[float] = None,
) -> GapAnalysis:
    """Run full gap analysis across JaCoCo, PIT, Descartes, Surefire, and static test scan."""
    disc = discover_reports(
        repo_path,
        ctx,
        module_filter=module,
        coverage_override=coverage,
        mutations_override=mutations,
        reference_ts=reference_ts,
    )
    repo_root = disc.project.repo_root
    index = build_source_index(repo_root, ctx)
    test_scan = scan_repo_tests(disc.project, index=index, module_filter=module)
    git_root = detect_git_root(repo_root, ctx)

    sf_files: list[Path] = []
    for mr in disc.modules:
        sf_files.extend(mr.surefire_files)
    surefire = parse_surefire_files(sf_files) if sf_files else SurefireSummary()

    warnings: list[str] = list(disc.notes)
    if surefire.files_read > 0 and not surefire.is_green:
        warnings.append(
            f"⚠️ Test suite has {surefire.failures} failure(s) and {surefire.errors} error(s) — "
            "PIT mutation results require a green suite to be reliable."
        )

    has_jacoco = any(mr.jacoco is not None for mr in disc.modules)
    has_pit = any(mr.pit is not None for mr in disc.modules)
    has_descartes = any(mr.descartes is not None for mr in disc.modules)
    has_matrix = False

    tot_cov_lines = 0
    tot_all_lines = 0
    tot_mut_det = 0
    tot_mut_cov = 0

    src_cache: dict[Path, SourceInspection] = {}
    churn_cache: dict[Path, float] = {}

    def _get_src(p: Optional[Path]) -> Optional[SourceInspection]:
        if p is None or not p.is_file():
            return None
        if p not in src_cache:
            src_cache[p] = _inspect_source_file(p)
        return src_cache[p]

    def _get_churn(p: Optional[Path]) -> float:
        if p is None or git_root is None:
            return 1.0
        if p not in churn_cache:
            try:
                rel = p.resolve().relative_to(git_root.resolve()).as_posix()
                cnt = git_file_churn_90d(git_root, rel, ctx)
            except Exception:
                cnt = 0
            churn_cache[p] = 1.0 + min(cnt, 10) / 10.0
        return churn_cache[p]

    gaps: list[MethodGap] = []
    fully_checked: list[str] = []
    trivial_excluded = 0
    seen_jacoco_paths: set[Path] = set()

    for mr in disc.modules:
        jrep: Optional[JacocoReport] = None
        if mr.jacoco is not None:
            if mr.jacoco.staleness.warning:
                warnings.append(f"{mr.module.name}: {mr.jacoco.staleness.warning}")
            if mr.jacoco.path not in seen_jacoco_paths:
                seen_jacoco_paths.add(mr.jacoco.path)
                jrep = parse_jacoco_xml(mr.jacoco.path)
                lc = jrep.totals.get("LINE")
                if lc:
                    tot_cov_lines += lc.covered
                    tot_all_lines += lc.total

        prep: Optional[PitReport] = None
        if mr.pit is not None:
            if mr.pit.staleness.warning:
                warnings.append(f"{mr.module.name}: {mr.pit.staleness.warning}")
            prep = load_pit_merged(mr.pit.path, mr.pit.older)
            if prep.has_full_matrix:
                has_matrix = True
            tot_mut_det += prep.totals.detected
            tot_mut_cov += prep.totals.covered_viable

        drep: Optional[DescartesReport] = None
        if mr.descartes is not None:
            drep = parse_descartes_json(mr.descartes.path)

        if jrep is None and prep is None and drep is None:
            continue

        # Collect method keys across JaCoCo, PIT, and Descartes
        jacoco_by_key: dict[tuple[str, str, str], JacocoMethod] = {}
        if jrep is not None:
            for jm in jrep.methods:
                if jm.is_lambda or jm.is_inner_class:
                    continue
                jacoco_by_key[(jm.class_fqcn, jm.name, jm.desc)] = jm

        all_keys: list[tuple[str, str, str]] = list(jacoco_by_key.keys())
        if prep is not None:
            for k in prep.by_method:
                if "$" not in k[0] and k not in jacoco_by_key:
                    all_keys.append(k)
        if drep is not None:
            for k in drep.by_key:
                if "$" not in k[0] and k not in all_keys:
                    all_keys.append(k)

        for key in all_keys:
            cls_fqcn, m_name, m_desc = key
            jm = jacoco_by_key.get(key)
            muts = prep.by_method.get(key, []) if prep is not None else []
            dm: Optional[DescartesMethod] = drep.by_key.get(key) if drep is not None else None

            sf_candidates = resolve_class_files(cls_fqcn, index, jm.source_file if jm else "")
            src_path = sf_candidates[0] if sf_candidates else None
            src_info = _get_src(src_path)

            first_line = jm.first_line if jm else (dm.line if dm else (min((m.line_number for m in muts if m.line_number > 0), default=1)))
            end_line = jm.end_line if jm else max((m.line_number for m in muts), default=first_line)

            if ctx.settings.exclude_trivial and is_trivial_method(
                jm, cls_fqcn, m_name, m_desc, src_info, first_line, end_line
            ):
                trivial_excluded += 1
                continue

            # Coverage stats
            if jm is not None:
                l_cov = jm.lines.covered
                l_tot = jm.lines.total
                line_pct = jm.line_pct
                comp = jm.total_complexity
                crap = jm.crap_score
                sig = jm.short_signature
            else:
                l_cov = 0
                l_tot = 0
                line_pct = 100.0 if any(m.has_coverage for m in muts) else 0.0
                comp = 1
                crap = 1.0
                simple = cls_fqcn.rsplit(".", 1)[-1]
                from test_gap_mcp.jacoco import format_jvm_descriptor
                pstr, _ = format_jvm_descriptor(m_desc)
                sig = f"{simple}.{m_name}{pstr}"

            # Mutation stats
            m_total = len(muts)
            m_non_viable = sum(1 for m in muts if m.status == "NON_VIABLE")
            m_nocov = sum(1 for m in muts if m.status == "NO_COVERAGE")
            m_covered = max(0, m_total - m_non_viable - m_nocov)
            m_detected = sum(1 for m in muts if m.is_detected)
            m_survived_list = [m for m in muts if m.status == "SURVIVED"]
            m_survived = len(m_survived_list)

            # Determine tests that ran this method (matrix or static fallback)
            ran_tests: list[str] = []
            ran_source = ""
            if prep is not None and prep.has_full_matrix and muts:
                seen_t: set[str] = set()
                for m in muts:
                    for raw_t in (*m.succeeding_tests, *m.killing_tests, *m.covering_tests):
                        ft = format_pit_test_name(raw_t)
                        if ft and ft not in seen_t:
                            seen_t.add(ft)
                            ran_tests.append(ft)
                if ran_tests:
                    ran_source = "matrix"
            if not ran_tests and dm is not None and dm.tests:
                ran_tests = [format_pit_test_name(t) for t in dm.tests if t]
                ran_source = "matrix"
            if not ran_tests:
                static_callers = test_scan.by_prod_method.get((cls_fqcn, m_name), [])
                if static_callers:
                    ran_tests = [tm.qualified_name for tm in static_callers]
                    ran_source = "static scan"

            weak_notes = _match_test_smells_for_tests(ran_tests, test_scan)

            # Build surviving mutant plain-language descriptions
            surv_details: list[tuple[int, str, str]] = []
            for m in sorted(m_survived_list, key=lambda x: x.line_number):
                src_line = ""
                if src_info and 0 < m.line_number <= len(src_info.lines):
                    src_line = src_info.lines[m.line_number - 1]
                meaning, idea = describe_mutant(m.mutator, m.description, src_line, m.ordinal, m.siblings)
                surv_details.append((m.line_number, meaning, idea))

            if dm is not None and dm.classification == "pseudo-tested" and not surv_details:
                for dmut in dm.mutations:
                    if dmut.result == "not-detected":
                        src_line = ""
                        if src_info and 0 < dm.line <= len(src_info.lines):
                            src_line = src_info.lines[dm.line - 1]
                        meaning, idea = describe_mutant(dmut.operator, "", src_line)
                        surv_details.append((dm.line, meaning, idea))

            # Classify G1 / G2 / G3 / Checked
            kind = ""
            authority = ""
            unchecked_frac = 0.0
            kind_weight = 0.0

            if dm is not None and dm.classification == "pseudo-tested" and line_pct >= 80.0:
                kind = "G1"
                authority = "Descartes pseudo-tested"
                kind_weight = 3.0
                unchecked_frac = (m_survived / m_covered) if m_covered > 0 else 1.0
            elif (
                line_pct >= 80.0
                and m_covered >= ctx.settings.min_mutants
                and m_detected == 0
                and m_survived > 0
            ):
                kind = "G1"
                authority = "inferred from PIT mutants"
                kind_weight = 3.0
                unchecked_frac = m_survived / m_covered
            elif (
                (m_covered > 0 and m_detected > 0 and m_survived > 0)
                or (dm is not None and dm.classification == "partially-tested")
            ):
                kind = "G2"
                authority = "Descartes partially-tested" if (dm and dm.classification == "partially-tested") else "PIT mutants"
                kind_weight = 2.0
                unchecked_frac = (m_survived / m_covered) if m_covered > 0 else 0.5
            elif l_tot > 0 and line_pct < 50.0 and (comp >= min_complexity or crap >= min_crap):
                kind = "G3"
                authority = "JaCoCo coverage"
                kind_weight = 1.5
                unchecked_frac = (l_tot - l_cov) / l_tot
            elif (m_covered > 0 and m_survived == 0 and m_detected > 0) or (dm and dm.classification == "tested" and m_survived == 0):
                simple_sig = f"{cls_fqcn.rsplit('.', 1)[-1]}.{m_name}"
                if simple_sig not in fully_checked:
                    fully_checked.append(simple_sig)
                continue
            else:
                continue

            churn_f = _get_churn(src_path)
            vis_f = 1.2 if _is_public_method(src_info, m_name, first_line) else 1.0
            risk = kind_weight * (1.0 + math.log2(1.0 + max(1, comp))) * unchecked_frac * churn_f * vis_f

            gaps.append(
                MethodGap(
                    module=mr.module.name,
                    class_fqcn=cls_fqcn,
                    method_name=m_name,
                    method_desc=m_desc,
                    signature=sig,
                    source_file=src_path,
                    first_line=first_line,
                    end_line=end_line,
                    kind=kind,
                    line_cov_pct=line_pct,
                    lines_covered=l_cov,
                    lines_total=l_tot,
                    complexity=comp,
                    crap_score=crap,
                    mutants_total=m_total,
                    mutants_covered=m_covered,
                    mutants_detected=m_detected,
                    mutants_survived=m_survived,
                    mutants_no_coverage=m_nocov,
                    risk_score=risk,
                    kind_weight=kind_weight,
                    unchecked_fraction=unchecked_frac,
                    churn_factor=churn_f,
                    visibility_factor=vis_f,
                    authority=authority,
                    surviving_details=surv_details,
                    ran_by_tests=ran_tests,
                    ran_by_source=ran_source,
                    weak_test_notes=weak_notes,
                )
            )

    gaps.sort(key=lambda g: (-g.risk_score, g.kind, -g.complexity, g.signature))

    overall_line_pct = (tot_cov_lines / tot_all_lines * 100.0) if tot_all_lines > 0 else None
    overall_strength_pct = (tot_mut_det / tot_mut_cov * 100.0) if tot_mut_cov > 0 else None

    return GapAnalysis(
        repo_root=repo_root,
        discovered=disc,
        index=index,
        test_scan=test_scan,
        surefire=surefire,
        has_jacoco=has_jacoco,
        has_pit=has_pit,
        has_descartes=has_descartes,
        has_matrix=has_matrix,
        overall_line_cov_pct=overall_line_pct,
        overall_lines_covered=tot_cov_lines,
        overall_lines_total=tot_all_lines,
        overall_test_strength_pct=overall_strength_pct,
        overall_mutants_detected=tot_mut_det,
        overall_mutants_covered=tot_mut_cov,
        gaps=gaps,
        fully_checked=fully_checked,
        trivial_excluded=trivial_excluded,
        warnings=warnings,
    )
