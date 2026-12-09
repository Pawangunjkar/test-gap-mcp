"""
Gap MCP tools: `testgap_find_gaps`, `testgap_uncovered`, `testgap_scan_tests`,
`testgap_method`, and `testgap://mutators` resource (`testgap_diff` added in Phase 5).

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Optional

import anyio
from mcp.types import ToolAnnotations

from test_gap_mcp.discover import discover_reports, format_age
from test_gap_mcp.gaps import GapAnalysis, MethodGap, analyze_gaps
from test_gap_mcp.git_tools import (
    detect_git_root,
    git_diff_java_hunks,
    git_head_commit_timestamp,
    resolve_ref,
)
from test_gap_mcp.hints import call, clip, plural
from test_gap_mcp.jacoco import LineCoverage, format_jvm_descriptor, parse_jacoco_xml
from test_gap_mcp.mutators import describe_mutant, render_mutators_markdown
from test_gap_mcp.pit import load_pit_merged, PitMutant, format_pit_test_name, parse_pit_xml
from test_gap_mcp.project import inspect_project
from test_gap_mcp.safety import SafetyError, _clamp, _guarded, resolve_allowed
from test_gap_mcp.source_map import build_source_index, resolve_class_files
from test_gap_mcp.testscan import scan_repo_tests

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP
    from test_gap_mcp.context import GapContext

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


def _format_reports_summary(analysis: GapAnalysis) -> list[str]:
    parts: list[str] = []
    for mr in analysis.discovered.modules:
        mod_name = mr.module.name
        if mr.jacoco is not None:
            rel = mr.jacoco.path.relative_to(analysis.repo_root).as_posix() if mr.jacoco.path.is_relative_to(analysis.repo_root) else str(mr.jacoco.path)
            parts.append(f"{rel} ({format_age(mr.jacoco.mtime)})")
        else:
            parts.append(f"{mod_name}: no JaCoCo report")
        if mr.pit is not None:
            rel = mr.pit.path.relative_to(analysis.repo_root).as_posix() if mr.pit.path.is_relative_to(analysis.repo_root) else str(mr.pit.path)
            matrix_tag = "full matrix" if analysis.has_matrix else "no matrix"
            older_note = (
                f"; classes it lacks come from {len(mr.pit.older)} older {'report' if len(mr.pit.older) == 1 else 'reports'}"
                if mr.pit.older else ""
            )
            parts.append(f"{rel} ({format_age(mr.pit.mtime)}, {matrix_tag}{older_note})")
        else:
            parts.append(f"{mod_name}: no PIT report")
        if mr.descartes is not None:
            parts.append(f"{mr.descartes.path.name} (Descartes)")
    lines = ["ℹ️ Reports: " + ", ".join(parts)]
    for w in analysis.warnings:
        lines.append(w)
    return lines


def _format_gap_detail(g: MethodGap) -> list[str]:
    out: list[str] = []
    if g.ran_by_tests:
        tests_str = ", ".join(g.ran_by_tests[:3])
        if len(g.ran_by_tests) > 3:
            tests_str += f" (+{len(g.ran_by_tests) - 3} more)"
        src_note = "static scan fallback" if g.ran_by_source == "static scan" else ""
        weak_str = f" ({'; '.join(g.weak_test_notes)})" if g.weak_test_notes else ""
        if g.kind == "G1":
            suffix = f" [{src_note}]" if src_note else ""
            out.append(f"      ran by {tests_str} — passed with every mutant{weak_str}{suffix}")
        else:
            suffix = f" ({src_note})" if src_note else ""
            out.append(f"      ran by {tests_str}{weak_str}{suffix}")
    if g.surviving_details:
        shown: list[str] = []
        for ln, meaning, _ in g.surviving_details[:3]:
            shown.append(f"line {ln}: {meaning}")
        if len(g.surviving_details) > 3:
            shown.append(f"+{len(g.surviving_details) - 3} more surviving")
        out.append("      not checked: " + "; ".join(shown))
    out.append(
        f"      factors: kind={g.kind_weight:g} × (1+log2(1+cx={g.complexity})) × "
        f"unchecked={g.unchecked_fraction:.2f} × churn={g.churn_factor:.1f} × vis={g.visibility_factor:.1f}"
    )
    return out


def register_gap_tools(mcp: "FastMCP", ctx: "GapContext") -> None:
    """Register Gap MCP tools and `testgap://mutators` resource."""

    @mcp.resource("testgap://mutators")
    def mutators_resource() -> str:
        """Markdown catalogue of all documented PIT DEFAULTS, STRONGER, ALL, and Descartes mutators."""
        return render_mutators_markdown()

    # ============================================================
    # CATEGORY 2: Gap Analysis (4 tools in Phase 3 + diff in Phase 5)
    # ============================================================

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
    @_guarded
    async def testgap_find_gaps(
        repo_path: str,
        coverage: str = "",
        mutations: str = "",
        module: str = "",
        kinds: str = "G1,G2,G3,G4",
        max_items: int = 20,
        offset: int = 0,
    ) -> str:
        """Combine JaCoCo coverage, PIT/Descartes mutations, and static test scan to rank test gaps (G1–G4).

        Args:
            repo_path: Java/Maven/Gradle repository folder inside TESTGAP_ALLOWED_ROOTS.
            coverage: Optional explicit path to a JaCoCo `jacoco.xml` report.
            mutations: Optional explicit path to a PIT `mutations.xml` report.
            module: Optional Maven/Gradle module name filter.
            kinds: Comma-separated gap kinds to include (default `G1,G2,G3,G4`).
            max_items: Maximum ranked method gaps to display (1–100, default 20).
            offset: Pagination offset for ranked method gaps (default 0).
        """
        def _work() -> str:
            cov_arg = str(resolve_allowed(coverage, ctx.settings.allowed_roots)) if coverage.strip() else ""
            mut_arg = str(resolve_allowed(mutations, ctx.settings.allowed_roots)) if mutations.strip() else ""
            analysis = analyze_gaps(
                repo_path,
                ctx,
                coverage=cov_arg,
                mutations=mut_arg,
                module=module,
            )

            want_kinds = {k.strip().upper() for k in kinds.split(",") if k.strip()} or {"G1", "G2", "G3", "G4"}
            limit = _clamp(max_items, 1, 100, default=20)
            start = max(0, int(offset))

            if not analysis.has_jacoco and not analysis.has_pit and not analysis.has_descartes:
                mods_missing = ", ".join(m.module.name for m in analysis.discovered.modules)
                lines = [
                    f"🎯 Test gaps — {analysis.repo_root.name} ({plural(len(analysis.discovered.modules), 'module')})",
                    f"⚠️ No JaCoCo or PIT reports found for {mods_missing}.",
                ]
                if analysis.test_scan.smells:
                    lines.append("\nTest smells (from static test scan)")
                    for tm, _kind, msg, _ln in analysis.test_scan.smells[:15]:
                        lines.append(f"  ⚠️ {clip(tm.qualified_name, 38):<38}  {msg}")
                lines.append("\nNext")
                lines.append("  1. " + call("testgap_run_coverage", repo_path=str(analysis.repo_root)) + " — run JaCoCo coverage on a copy (needs TESTGAP_ALLOW_BUILD=true)")
                lines.append("  2. " + call("testgap_run_mutations", repo_path=str(analysis.repo_root), target_classes=None) + " — run PIT mutation testing on target classes")
                return "\n".join(lines)

            mod_count = len(analysis.discovered.modules)
            out = [f"🎯 Test gaps — {analysis.repo_root.name} ({plural(mod_count, 'module')})"]
            out.extend(_format_reports_summary(analysis))

            if analysis.discovered.any_stale:
                out.append("⚠️ Gap rankings below use stale reports; re-run coverage/mutations for fresh results.")

            cov_str = f"{analysis.overall_line_cov_pct:.0f}%" if analysis.overall_line_cov_pct is not None else "n/a"
            str_str = f"{analysis.overall_test_strength_pct:.0f}%" if analysis.overall_test_strength_pct is not None else "n/a"
            out.append(f"📈 Lines run by tests {cov_str}   🧬 Mutants detected among covered code (test strength) {str_str}")

            filtered_gaps = [g for g in analysis.gaps if g.kind in want_kinds]
            page = filtered_gaps[start : start + limit]

            if page:
                out.append("")
                out.append(f"{'Ranked gaps':<52}  {'kind':<4}  {'cov':>5}  {'mutants':>7}  {'survived':>8}  {'risk':>5}")
                for idx, g in enumerate(page, start=start + 1):
                    cov_col = f"{g.line_cov_pct:.0f}%" if g.lines_total > 0 or g.kind in ("G1", "G2") else "—"
                    mut_col = str(g.mutants_covered) if g.mutants_covered > 0 else "—"
                    surv_col = str(g.mutants_survived) if g.mutants_covered > 0 else "—"
                    crap_note = f"  CRAP {g.crap_score:.0f}" if g.kind == "G3" else ""
                    label = f"{idx:>3} {clip(g.signature, 47)}"
                    out.append(
                        f"{label:<52}  {g.kind:<4}  {cov_col:>5}  {mut_col:>7}  {surv_col:>8}  {g.risk_score:>5.1f}{crap_note}"
                    )
                    out.extend(_format_gap_detail(g))
                if start + limit < len(filtered_gaps):
                    out.append(
                        f"  ... showing {start + 1}–{start + len(page)} of {len(filtered_gaps)} "
                        f"(pass offset={start + limit} to see more)"
                    )
            else:
                out.append("\n✅ No G1–G3 gaps matched the current filters.")

            note_bits: list[str] = []
            if analysis.trivial_excluded:
                note_bits.append(f"{plural(analysis.trivial_excluded, 'trivial method')} excluded")
            if analysis.fully_checked:
                shown_fc = ", ".join(analysis.fully_checked[:5])
                if len(analysis.fully_checked) > 5:
                    shown_fc += f" (+{len(analysis.fully_checked) - 5} more)"
                note_bits.append(f"{shown_fc} fully checked")
            if note_bits:
                out.append(f"  ({'; '.join(note_bits)})")

            if "G4" in want_kinds:
                g4_smells = [s for s in analysis.test_scan.smells if s[1] != "sleep"]
                if g4_smells:
                    out.append("\nTest smells")
                    for tm, _kind, msg, _ln in g4_smells[:12]:
                        out.append(f"  ⚠️ {clip(tm.qualified_name, 46):<46}  {msg}")
                    if len(g4_smells) > 12:
                        out.append(f"  ... and {len(g4_smells) - 12} more (run testgap_scan_tests to list all)")

            # Store summary for testgap_report
            ctx.last_analysis = {
                "mode": "find_gaps",
                "repo_path": str(analysis.repo_root),
                "analysis": analysis,
            }

            # Next calls
            out.append("\nNext")
            next_calls: list[str] = []
            g1_g2 = [g for g in filtered_gaps if g.kind in ("G1", "G2")]
            if g1_g2:
                top = g1_g2[0]
                next_calls.append(
                    call(
                        "testgap_suggest_tests",
                        repo_path=str(analysis.repo_root),
                        class_name=top.class_fqcn,
                        method=top.method_name,
                    )
                )
            if len(g1_g2) > 1:
                second = g1_g2[1]
                next_calls.append(
                    call(
                        "testgap_method",
                        repo_path=str(analysis.repo_root),
                        class_name=second.class_fqcn,
                        method=second.method_name,
                    )
                )
            elif g1_g2:
                top = g1_g2[0]
                next_calls.append(
                    call(
                        "testgap_method",
                        repo_path=str(analysis.repo_root),
                        class_name=top.class_fqcn,
                        method=top.method_name,
                    )
                )
            missing_pit_mods = [mr.module for mr in analysis.discovered.modules if mr.pit is None]
            if missing_pit_mods:
                mm = missing_pit_mods[0]
                pkg_guess = "com.*"
                for fq, paths in sorted(analysis.index.class_to_files.items()):
                    if "." in fq and any(p.is_relative_to(mm.root) for p in paths):
                        pkg_guess = fq.rsplit(".", 1)[0] + ".*"
                        break
                next_calls.append(
                    call(
                        "testgap_run_mutations",
                        repo_path=str(analysis.repo_root),
                        target_classes=pkg_guess,
                        module=mm.name,
                    )
                )
            elif g1_g2:
                top = g1_g2[0]
                next_calls.append(
                    call(
                        "testgap_run_mutations",
                        repo_path=str(analysis.repo_root),
                        target_classes=top.class_fqcn,
                    )
                )
            for idx, nc in enumerate(next_calls[:3], start=1):
                out.append(f"  {idx}. {nc}")

            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
    @_guarded
    async def testgap_uncovered(
        repo_path: str,
        coverage: str = "",
        min_complexity: int = 3,
        max_items: int = 20,
    ) -> str:
        """List risky uncovered or under-covered methods (G3: line coverage < 50% and complexity >= min_complexity or CRAP >= 30).

        Args:
            repo_path: Repository folder inside TESTGAP_ALLOWED_ROOTS.
            coverage: Optional explicit path to `jacoco.xml`.
            min_complexity: Minimum cyclomatic complexity to include (default 3).
            max_items: Maximum items to show (1–100, default 20).
        """
        def _work() -> str:
            cov_arg = str(resolve_allowed(coverage, ctx.settings.allowed_roots)) if coverage.strip() else ""
            analysis = analyze_gaps(
                repo_path,
                ctx,
                coverage=cov_arg,
                min_complexity=max(1, int(min_complexity)),
            )
            limit = _clamp(max_items, 1, 100, default=20)
            g3 = [g for g in analysis.gaps if g.kind == "G3"][:limit]

            out = [f"📈 Risky uncovered methods (G3) — {analysis.repo_root.name}"]
            out.extend(_format_reports_summary(analysis))
            if not g3:
                out.append(f"\n✅ No uncovered risky methods found with complexity >= {min_complexity} (or CRAP >= 30).")
            else:
                out.append("")
                out.append(f"  {'method':<44}  {'cov':>5}  {'missed':>6}  {'cx':>4}  {'CRAP':>6}  {'risk':>5}")
                for g in g3:
                    missed = max(0, g.lines_total - g.lines_covered)
                    out.append(
                        f"  {clip(g.signature, 44):<44}  {g.line_cov_pct:>4.0f}%  {missed:>6}  "
                        f"{g.complexity:>4}  {g.crap_score:>6.1f}  {g.risk_score:>5.1f}"
                    )

            out.append("\nNext")
            if g3:
                out.append("  1. " + call("testgap_method", repo_path=str(analysis.repo_root), class_name=g3[0].class_fqcn, method=g3[0].method_name))
            else:
                out.append("  1. " + call("testgap_find_gaps", repo_path=str(analysis.repo_root)))
            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
    @_guarded
    async def testgap_scan_tests(
        repo_path: str,
        module: str = "",
        max_items: int = 50,
    ) -> str:
        """Scan test sources statically for test smells (G4: no assertion, isNotNull-only, always-true, swallowed exceptions, @Disabled, Thread.sleep).

        Args:
            repo_path: Repository folder inside TESTGAP_ALLOWED_ROOTS.
            module: Optional module name filter.
            max_items: Maximum findings to list (1–200, default 50).
        """
        def _work() -> str:
            proj = inspect_project(repo_path, ctx)
            index = build_source_index(proj.repo_root, ctx)
            scan = scan_repo_tests(proj, index=index, module_filter=module)
            limit = _clamp(max_items, 1, 200, default=50)

            out = [
                f"🧪 Static test scan — {proj.repo_root.name} "
                f"({plural(scan.files_scanned, 'test file')}, {plural(scan.tests_found, 'test method')})"
            ]
            smells = scan.smells
            if not smells:
                out.append("  ✅ No test smells detected.")
            else:
                grouped: dict[str, list[tuple[str, str, int, list[str]]]] = {}
                for tm, kind, msg, ln in smells[:limit]:
                    calls = [f"{c[0].rsplit('.', 1)[-1]}.{c[1]}" for c in tm.called_methods]
                    grouped.setdefault(kind, []).append((tm.qualified_name, msg, ln, calls))

                labels = {
                    "weak_only": "Weak assertions only (G4)",
                    "no_assertion": "No assertions (G4)",
                    "always_passes": "Always-passing assertions (G4)",
                    "swallowed_exception": "Swallowed exceptions (G4)",
                    "disabled": "Disabled / ignored tests",
                    "sleep": "Slow / flaky Thread.sleep calls (info)",
                }
                for kind in ("weak_only", "no_assertion", "always_passes", "swallowed_exception", "disabled", "sleep"):
                    items = grouped.get(kind)
                    if not items:
                        continue
                    out.append(f"\n{labels[kind]} ({len(items)})")
                    for qname, msg, ln, calls in items:
                        call_note = f" -> calls {', '.join(calls)}" if calls else ""
                        out.append(f"  ⚠️ {clip(qname, 46):<46}  line {ln}: {msg}{call_note}")
                if len(smells) > limit:
                    out.append(f"\n  ... showing {limit} of {len(smells)} findings (increase max_items= to view all)")

            out.append("\nNext")
            out.append("  1. " + call("testgap_find_gaps", repo_path=str(proj.repo_root)) + " — combine smells with JaCoCo and PIT")
            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
    @_guarded
    async def testgap_method(
        repo_path: str,
        class_name: str,
        method: str,
        coverage: str = "",
        mutations: str = "",
    ) -> str:
        """Deep dive on a single method: annotated source lines (✔/✘/◐), surviving mutants in plain words, and tests that ran it.

        Args:
            repo_path: Repository folder inside TESTGAP_ALLOWED_ROOTS.
            class_name: Fully-qualified or simple Java class name (e.g. `com.acme.pricing.PriceCalculator`).
            method: Method name (e.g. `applyDiscount`), or `name(Arg1, Arg2)` if overloaded.
            coverage: Optional explicit `jacoco.xml` path.
            mutations: Optional explicit `mutations.xml` path.
        """
        def _work() -> str:
            cov_arg = str(resolve_allowed(coverage, ctx.settings.allowed_roots)) if coverage.strip() else ""
            mut_arg = str(resolve_allowed(mutations, ctx.settings.allowed_roots)) if mutations.strip() else ""
            disc = discover_reports(repo_path, ctx, coverage_override=cov_arg, mutations_override=mut_arg)
            repo_root = disc.project.repo_root
            index = build_source_index(repo_root, ctx)
            test_scan = scan_repo_tests(disc.project, index=index)

            src_files = resolve_class_files(class_name, index)
            resolved_fqcn = class_name.strip().replace("/", ".")
            if "." not in resolved_fqcn and src_files:
                for fq, paths in index.class_to_files.items():
                    if src_files[0] in paths and fq.endswith(f".{resolved_fqcn}"):
                        resolved_fqcn = fq
                        break

            # Parse reports across modules
            matching_jacoco = []
            jacoco_lines_map: dict[int, LineCoverage] = {}
            for mr in disc.modules:
                if mr.jacoco is None:
                    continue
                jrep = parse_jacoco_xml(mr.jacoco.path)
                for jm in jrep.methods:
                    if jm.class_fqcn == resolved_fqcn or jm.class_fqcn.endswith(f".{resolved_fqcn}"):
                        matching_jacoco.append((jm, jrep))

            matching_muts: list[PitMutant] = []
            has_matrix = False
            for mr in disc.modules:
                if mr.pit is None:
                    continue
                prep = load_pit_merged(mr.pit.path, mr.pit.older)
                if prep.has_full_matrix:
                    has_matrix = True
                for (mcls, mmeth, mdesc), mlist in prep.by_method.items():
                    if mcls == resolved_fqcn or mcls.endswith(f".{resolved_fqcn}"):
                        matching_muts.extend(mlist)

            target_m = method.strip()
            wanted_name = target_m.split("(", 1)[0].strip()
            wanted_params = ("(" + target_m.split("(", 1)[1].strip()) if "(" in target_m else ""

            cand_j = [(jm, jr) for jm, jr in matching_jacoco if jm.name == wanted_name]
            if wanted_params:
                cand_j = [(jm, jr) for jm, jr in cand_j if format_jvm_descriptor(jm.desc)[0].replace(" ", "") == wanted_params.replace(" ", "")]

            if len(cand_j) > 1:
                opts = "\n".join(f"  • {jm.name}{format_jvm_descriptor(jm.desc)[0]}" for jm, _ in cand_j)
                return (
                    f"⚠️ Method `{wanted_name}` is overloaded in `{resolved_fqcn}`. Re-run with parameter types:\n{opts}\n\n"
                    "Next\n  1. "
                    + call(
                        "testgap_method",
                        repo_path=str(repo_root),
                        class_name=resolved_fqcn,
                        method=f"{cand_j[0][0].name}{format_jvm_descriptor(cand_j[0][0].desc)[0]}",
                    )
                )

            chosen_j, chosen_jr = cand_j[0] if cand_j else (None, None)
            if chosen_j is not None and chosen_jr is not None:
                resolved_fqcn = chosen_j.class_fqcn
                jacoco_lines_map = chosen_jr.lines_for(chosen_j.package, chosen_j.source_file)

            meth_muts = [m for m in matching_muts if m.mutated_method == wanted_name]
            if chosen_j is not None:
                meth_muts = [m for m in meth_muts if m.method_description == chosen_j.desc] or meth_muts

            if chosen_j is None and not meth_muts:
                raise SafetyError(f"❌ Method `{method}` on `{class_name}` was not found in JaCoCo or PIT reports.")

            src_path = src_files[0] if src_files else None
            src_lines = src_path.read_text(encoding="utf-8", errors="replace").splitlines() if src_path and src_path.is_file() else []

            start_ln = chosen_j.first_line if chosen_j else min((m.line_number for m in meth_muts if m.line_number > 0), default=1)
            end_ln = chosen_j.end_line if chosen_j else max((m.line_number for m in meth_muts), default=start_ln)

            # Expand slightly upward to show method signature line
            disp_start = max(1, start_ln - 3)
            disp_end = min(len(src_lines), end_ln + 1) if src_lines else end_ln

            m_cov = sum(1 for m in meth_muts if m.has_coverage)
            m_det = sum(1 for m in meth_muts if m.is_detected)
            m_surv = sum(1 for m in meth_muts if m.status == "SURVIVED")

            if chosen_j and chosen_j.line_pct >= 80.0 and m_cov >= ctx.settings.min_mutants and m_det == 0 and m_surv > 0:
                g_label = "G1 — covered but not checked"
            elif m_cov > 0 and m_det > 0 and m_surv > 0:
                g_label = "G2 — partly checked"
            elif chosen_j and chosen_j.line_pct < 50.0:
                g_label = "G3 — not run / low coverage"
            elif m_cov > 0 and m_surv == 0:
                g_label = "Checked — all covered mutants detected"
            else:
                g_label = "Coverage only (no PIT data)"

            sig_disp = chosen_j.short_signature if chosen_j else f"{resolved_fqcn.rsplit('.', 1)[-1]}.{wanted_name}"
            out = [
                f"🎯 Method deep dive — {sig_disp}",
                f"  • Classification: {g_label}",
            ]
            if chosen_j is not None:
                b_txt = f"{chosen_j.branch_pct:.0f}% ({chosen_j.branches.covered}/{chosen_j.branches.total})" if chosen_j.branch_pct is not None else "n/a"
                out.append(
                    f"  • JaCoCo: line {chosen_j.line_pct:.0f}% ({chosen_j.lines.covered}/{chosen_j.lines.total}), "
                    f"branch {b_txt}, complexity {chosen_j.total_complexity}, CRAP {chosen_j.crap_score:.1f}"
                )
            if meth_muts:
                out.append(
                    f"  • PIT: {len(meth_muts)} mutants ({m_cov} covered, {m_det} detected, {m_surv} survived)"
                )

            if src_lines:
                rel_s = src_path.relative_to(repo_root).as_posix() if src_path and src_path.is_relative_to(repo_root) else str(src_path)
                out.append(f"\nSource ({rel_s}:{start_ln}–{end_ln})")
                muts_by_line: dict[int, list[PitMutant]] = {}
                for m in meth_muts:
                    muts_by_line.setdefault(m.line_number, []).append(m)

                for ln in range(disp_start, disp_end + 1):
                    lc = jacoco_lines_map.get(ln)
                    mark = lc.mark if lc else " "
                    code_ln = src_lines[ln - 1]
                    out.append(f"  {mark} {ln:>4} | {code_ln}")
                    for m in muts_by_line.get(ln, []):
                        meaning, _ = describe_mutant(m.mutator, m.description, code_ln, m.ordinal, m.siblings)
                        tag = "✅ KILLED" if m.is_detected else ("⚠️ SURVIVED" if m.status == "SURVIVED" else f"⬜ {m.status}")
                        out.append(f"         [{tag}] {meaning}")

            # Tests that ran it
            out.append("\nTests that ran this method")
            if has_matrix and meth_muts:
                killers = sorted({format_pit_test_name(t) for m in meth_muts for t in m.killing_tests if t})
                survivors = sorted({format_pit_test_name(t) for m in meth_muts for t in m.succeeding_tests if t})
                if killers:
                    out.append("  • Killed mutants: " + ", ".join(killers))
                if survivors:
                    out.append("  • Ran & passed anyway (succeedingTests): " + ", ".join(survivors))
                if not killers and not survivors:
                    out.append("  • None (no tests covered this method).")
            else:
                static_callers = test_scan.by_prod_method.get((resolved_fqcn, wanted_name), [])
                if static_callers:
                    out.append(
                        "  • Static scan fallback (no kill matrix): "
                        + ", ".join(tm.qualified_name for tm in static_callers)
                    )
                else:
                    out.append("  • None found in static test scan (no kill matrix).")

            out.append("\nNext")
            if m_surv > 0:
                out.append(
                    "  1. " + call("testgap_suggest_tests", repo_path=str(repo_root), class_name=resolved_fqcn, method=wanted_name)
                    + " — generate concrete test methods to kill surviving mutants"
                )
            out.append(
                f"  {'2' if m_surv > 0 else '1'}. "
                + call("testgap_run_mutations", repo_path=str(repo_root), target_classes=resolved_fqcn)
                + " — re-run PIT on this class"
            )
            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
    @_guarded
    async def testgap_diff(
        repo_path: str,
        base_ref: str,
        head_ref: str = "HEAD",
        coverage: str = "",
        mutations: str = "",
    ) -> str:
        """Scope coverage, mutants, and test gaps strictly to `.java` lines changed between `base_ref` and `head_ref` (via `git merge-base`).

        Args:
            repo_path: Git repository folder inside TESTGAP_ALLOWED_ROOTS.
            base_ref: Base branch, tag, or commit SHA (e.g. `main`).
            head_ref: Head branch or commit (default `HEAD`).
            coverage: Optional explicit `jacoco.xml` path.
            mutations: Optional explicit `mutations.xml` path.
        """
        def _work() -> str:
            repo_root = resolve_allowed(repo_path, ctx.settings.allowed_roots)
            git_root = detect_git_root(repo_root, ctx)
            if git_root is None:
                raise SafetyError(f"❌ '{repo_root}' is not a git repository.")

            base_sha, base_err = resolve_ref(git_root, base_ref, ctx)
            if base_err or not base_sha:
                raise SafetyError(base_err or f"❌ Unknown base_ref: {base_ref!r}")
            head_sha, head_err = resolve_ref(git_root, head_ref or "HEAD", ctx)
            if head_err or not head_sha:
                raise SafetyError(head_err or f"❌ Unknown head_ref: {head_ref!r}")

            changed_hunks, merge_base_sha, diff_err = git_diff_java_hunks(git_root, base_ref, head_ref, ctx)
            if diff_err:
                raise SafetyError(diff_err)

            if not changed_hunks:
                return (
                    f"ℹ️ No `.java` changes between `{base_ref}` and `{head_ref}` "
                    f"(merge-base {merge_base_sha[:7] if merge_base_sha else '?'}).\n\n"
                    "Next\n  1. " + call("testgap_find_gaps", repo_path=str(repo_root))
                )

            cov_arg = str(resolve_allowed(coverage, ctx.settings.allowed_roots)) if coverage.strip() else ""
            mut_arg = str(resolve_allowed(mutations, ctx.settings.allowed_roots)) if mutations.strip() else ""
            head_ts = git_head_commit_timestamp(git_root, head_sha, ctx)

            analysis = analyze_gaps(
                repo_root,
                ctx,
                coverage=cov_arg,
                mutations=mut_arg,
                reference_ts=float(head_ts) if head_ts is not None else None,
            )

            # Build per-file JaCoCo LineCoverage & PIT mutants lookups
            jacoco_by_rel: dict[str, dict[int, LineCoverage]] = {}
            for mr in analysis.discovered.modules:
                if mr.jacoco is None:
                    continue
                jrep = parse_jacoco_xml(mr.jacoco.path)
                for (pkg, sf_name), line_map in jrep.source_lines.items():
                    # Match against changed_hunks keys by package/sourcefile suffix
                    suffix = f"{pkg.replace('.', '/')}/{sf_name}" if pkg else sf_name
                    for rel_path in changed_hunks:
                        if rel_path.endswith(suffix):
                            jacoco_by_rel[rel_path] = line_map

            muts_by_rel: dict[str, list[PitMutant]] = {}
            for mr in analysis.discovered.modules:
                if mr.pit is None:
                    continue
                prep = load_pit_merged(mr.pit.path, mr.pit.older)
                for m in prep.mutants:
                    pkg_path = m.mutated_class.rpartition(".")[0].replace(".", "/")
                    suffix = f"{pkg_path}/{m.source_file}" if pkg_path else m.source_file
                    for rel_path in changed_hunks:
                        if rel_path.endswith(suffix):
                            muts_by_rel.setdefault(rel_path, []).append(m)

            # Filter changed files to production Java files intersecting main_roots (or any instrumented file)
            changed_cov_hits = 0
            changed_cov_total = 0
            changed_muts_total = 0
            changed_muts_surv = 0
            file_summaries: list[str] = []

            for rel_path, line_set in sorted(changed_hunks.items()):
                if "/src/test/" in f"/{rel_path}":
                    continue
                lmap = jacoco_by_rel.get(rel_path, {})
                mlist = muts_by_rel.get(rel_path, [])
                inst_lines = sorted(ln for ln in line_set if ln in lmap)
                cov_lines = [ln for ln in inst_lines if lmap[ln].ci > 0]
                changed_cov_hits += len(cov_lines)
                changed_cov_total += len(inst_lines)

                line_muts = [m for m in mlist if m.line_number in line_set]
                line_surv = [m for m in line_muts if m.status == "SURVIVED"]
                changed_muts_total += len(line_muts)
                changed_muts_surv += len(line_surv)

                file_summaries.append(
                    f"  • {rel_path}: {len(cov_lines)}/{len(inst_lines)} instrumented changed lines covered, "
                    f"{len(line_muts)} mutants on changed lines ({len(line_surv)} survived)"
                )

            # Intersecting method gaps
            diff_gaps: list[MethodGap] = []
            for g in analysis.gaps:
                if g.source_file is None:
                    continue
                try:
                    rel = g.source_file.resolve().relative_to(git_root.resolve()).as_posix()
                except Exception:
                    continue
                ch_lines = changed_hunks.get(rel)
                if not ch_lines:
                    continue
                if any(g.first_line <= ln <= g.end_line for ln in ch_lines):
                    diff_gaps.append(g)

            cov_summary = f"{changed_cov_hits}/{changed_cov_total}" if changed_cov_total > 0 else "0/0 (no instrumented lines)"
            out = [
                f"🎯 Diff test gaps — {git_root.name} ({base_ref}..{head_ref}, merge-base {merge_base_sha[:7]})",
            ]
            for w in analysis.warnings:
                out.append(f"  {w}")
            out.append(
                f"📈 changed lines covered: {cov_summary}   "
                f"🧬 mutants on changed lines: {changed_muts_total}, survived: {changed_muts_surv}"
            )
            if file_summaries:
                out.append("\nChanged production files")
                out.extend(file_summaries)

            if diff_gaps:
                out.append("\nMethods to fix before merge")
                out.append(f"  {'method':<48}  {'kind':<4}  {'cov':>5}  {'mut':>4}  {'surv':>4}  {'risk':>5}")
                for g in diff_gaps:
                    cov_col = f"{g.line_cov_pct:.0f}%" if g.lines_total > 0 else "—"
                    mut_col = str(g.mutants_covered) if g.mutants_covered > 0 else "—"
                    surv_col = str(g.mutants_survived) if g.mutants_covered > 0 else "—"
                    out.append(
                        f"  {clip(g.signature, 48):<48}  {g.kind:<4}  {cov_col:>5}  {mut_col:>4}  {surv_col:>4}  {g.risk_score:>5.1f}"
                    )
            else:
                out.append("\n✅ No G1–G3 gaps intersect the changed lines.")

            ctx.last_analysis = {
                "mode": "diff",
                "repo_path": str(analysis.repo_root),
                "base_ref": base_ref,
                "head_ref": head_ref,
                "merge_base": merge_base_sha,
                "changed_lines_covered": cov_summary,
                "mutants_on_changed_lines": changed_muts_total,
                "survived_on_changed_lines": changed_muts_surv,
                "diff_gaps": diff_gaps,
                "analysis": analysis,
            }

            out.append("\nNext")
            next_calls: list[str] = []
            if diff_gaps:
                top = diff_gaps[0]
                if top.mutants_survived > 0:
                    next_calls.append(
                        call("testgap_suggest_tests", repo_path=str(analysis.repo_root), class_name=top.class_fqcn, method=top.method_name)
                    )
                next_calls.append(
                    call("testgap_method", repo_path=str(analysis.repo_root), class_name=top.class_fqcn, method=top.method_name)
                )
            next_calls.append(call("testgap_report", repo_path=str(analysis.repo_root), save=True))
            for idx, nc in enumerate(next_calls[:3], start=1):
                out.append(f"  {idx}. {nc}")
            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)
