"""
Report-reading MCP tools: `testgap_read_coverage`, `testgap_read_mutations`, `testgap_read_tests`.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import anyio
from mcp.types import ToolAnnotations

from test_gap_mcp.discover import discover_reports, format_age
from test_gap_mcp.hints import call, clip, plural
from test_gap_mcp.jacoco import JacocoMethod, parse_jacoco_xml
from test_gap_mcp.pit import (
    STATUS_LEGEND,
    format_pit_test_name,
    parse_descartes_json,
    parse_pit_xml,
)
from test_gap_mcp.safety import SafetyError, _guarded, resolve_allowed
from test_gap_mcp.surefire import parse_surefire_files

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP
    from test_gap_mcp.context import GapContext

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


def _format_jacoco_section(label: str, xml_path: Path, age_str: str, stale_warn: str) -> tuple[list[str], list[JacocoMethod]]:
    rep = parse_jacoco_xml(xml_path)
    line_ctr = rep.totals.get("LINE")
    branch_ctr = rep.totals.get("BRANCH")
    line_pct = f"{line_ctr.pct:.1f}%" if line_ctr and line_ctr.total else "n/a"
    branch_pct = f"{branch_ctr.pct:.1f}%" if branch_ctr and branch_ctr.total else "n/a"

    lines = [
        f"📈 JaCoCo coverage — {label} ({xml_path.name}, {age_str})",
        f"  • Path: {xml_path}",
        f"  • Totals: lines {line_ctr.covered}/{line_ctr.total} ({line_pct})"
        + (f", branches {branch_ctr.covered}/{branch_ctr.total} ({branch_pct})" if branch_ctr and branch_ctr.total else ""),
    ]
    if stale_warn:
        lines.append(f"  {stale_warn}")

    if rep.packages:
        lines.append("\nPackages")
        for pkg, ctrs in sorted(rep.packages.items()):
            lc = ctrs.get("LINE")
            bc = ctrs.get("BRANCH")
            l_txt = f"{lc.pct:.0f}% ({lc.covered}/{lc.total})" if lc and lc.total else "n/a"
            b_txt = f", branch {bc.pct:.0f}%" if bc and bc.total else ""
            lines.append(f"  • {pkg or '(default)'}: line {l_txt}{b_txt}")

    if rep.classes:
        lines.append(f"\nClasses ({len(rep.classes)})")
        lines.append(f"  {'class':<38}  {'line':>7}  {'branch':>7}  {'cx':>4}")
        for cls_fqcn, jc in sorted(rep.classes.items()):
            if "$" in cls_fqcn:
                continue
            l_txt = f"{jc.lines.pct:.0f}%" if jc.lines.total else "—"
            b_txt = f"{jc.branches.pct:.0f}%" if jc.branches.total else "—"
            lines.append(f"  {clip(cls_fqcn, 38):<38}  {l_txt:>7}  {b_txt:>7}  {jc.complexity.total:>4}")

    return lines, rep.methods


def _resolve_jacoco_inputs(target: Path, ctx: "GapContext") -> list[tuple[str, Path, str, str]]:
    if target.is_file():
        return [(target.stem, target, format_age(target.stat().st_mtime), "")]
    if (target / "pom.xml").is_file() or (target / "build.gradle").is_file() or (target / "build.gradle.kts").is_file():
        disc = discover_reports(target, ctx)
        out: list[tuple[str, Path, str, str]] = []
        for mr in disc.modules:
            if mr.jacoco is not None:
                out.append((
                    mr.module.name,
                    mr.jacoco.path,
                    format_age(mr.jacoco.mtime),
                    mr.jacoco.staleness.warning,
                ))
        if out:
            return out
    cands = sorted(target.rglob("jacoco*.xml"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not cands:
        raise SafetyError(
            f"❌ No JaCoCo XML reports found under '{target}'. Run testgap_run_coverage or generate target/site/jacoco/jacoco.xml."
        )
    newest = cands[0]
    return [(newest.parent.name, newest, format_age(newest.stat().st_mtime), "")]


def _resolve_pit_inputs(target: Path, ctx: "GapContext") -> tuple[list[tuple[str, Path, str, str]], list[tuple[str, Path, str]]]:
    pit_items: list[tuple[str, Path, str, str]] = []
    desc_items: list[tuple[str, Path, str]] = []
    if target.is_file():
        if target.suffix.lower() == ".json":
            desc_items.append((target.parent.name, target, format_age(target.stat().st_mtime)))
            sib = target.parent / "mutations.xml"
            if sib.is_file():
                pit_items.append((sib.parent.name, sib, format_age(sib.stat().st_mtime), ""))
        else:
            pit_items.append((target.parent.name, target, format_age(target.stat().st_mtime), ""))
            sib = target.parent / "methods.json"
            if sib.is_file():
                desc_items.append((sib.parent.name, sib, format_age(sib.stat().st_mtime)))
        return pit_items, desc_items

    if (target / "pom.xml").is_file() or (target / "build.gradle").is_file() or (target / "build.gradle.kts").is_file():
        disc = discover_reports(target, ctx)
        for mr in disc.modules:
            if mr.pit is not None:
                pit_items.append((mr.module.name, mr.pit.path, format_age(mr.pit.mtime), mr.pit.staleness.warning))
            if mr.descartes is not None:
                desc_items.append((mr.module.name, mr.descartes.path, format_age(mr.descartes.mtime)))
        if pit_items or desc_items:
            return pit_items, desc_items

    mut_cands = sorted(target.rglob("mutations.xml"), key=lambda p: p.stat().st_mtime, reverse=True)
    desc_cands = sorted(target.rglob("methods.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if mut_cands:
        newest = mut_cands[0]
        pit_items.append((newest.parent.name, newest, format_age(newest.stat().st_mtime), ""))
    if desc_cands:
        newest_d = desc_cands[0]
        desc_items.append((newest_d.parent.name, newest_d, format_age(newest_d.stat().st_mtime)))
    if not pit_items and not desc_items:
        raise SafetyError(
            f"❌ No PIT mutations.xml or Descartes methods.json found under '{target}'."
        )
    return pit_items, desc_items


def _infer_repo_root(target: Path) -> Optional[str]:
    """Walk up from a report file/folder inside `target/` or `build/` to find the repo root."""
    cur = target if target.is_dir() else target.parent
    for _ in range(8):
        if (cur / "pom.xml").is_file() or (cur / "build.gradle").is_file() or (cur / "build.gradle.kts").is_file() or (cur / ".git").exists():
            # Keep walking up if this is a module inside a multi-module repo
            parent = cur.parent
            if parent != cur and ((parent / "pom.xml").is_file() or (parent / ".git").exists()):
                cur = parent
                continue
            return str(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    return None
def _resolve_surefire_files(target: Path, ctx: "GapContext") -> tuple[list[Path], str]:
    if target.is_file():
        return [target], ""
    if (target / "pom.xml").is_file() or (target / "build.gradle").is_file() or (target / "build.gradle.kts").is_file():
        disc = discover_reports(target, ctx)
        files: list[Path] = []
        warns: list[str] = []
        for mr in disc.modules:
            files.extend(mr.surefire_files)
            if mr.surefire_staleness.warning:
                warns.append(f"{mr.module.name}: {mr.surefire_staleness.warning}")
        if files:
            return files, "\n".join(warns)
    direct = sorted(p for p in target.glob("TEST-*.xml") if p.is_file())
    if direct:
        return direct, ""
    prefixed = sorted(p for p in target.glob("*TEST-*.xml") if p.is_file())
    if prefixed:
        return prefixed, ""
    deep = sorted(p for p in target.rglob("TEST-*.xml") if p.is_file())
    if not deep:
        raise SafetyError(f"❌ No Surefire/Failsafe TEST-*.xml files found under '{target}'.")
    return deep, ""


def register_report_tools(mcp: "FastMCP", ctx: "GapContext") -> None:
    """Register the 3 report-reading MCP tools."""

    # ============================================================
    # CATEGORY 1: Report Readers (3 tools)
    # ============================================================

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
    @_guarded
    async def testgap_read_coverage(path: str) -> str:
        """Read a JaCoCo XML report (or discover the newest report inside a repo/folder) and rank the worst 15 methods by CRAP.

        Args:
            path: Path to `jacoco.xml`, a `target/` report folder, or repository root inside TESTGAP_ALLOWED_ROOTS.
        """
        def _work() -> str:
            target = resolve_allowed(path, ctx.settings.allowed_roots)
            if not target.exists():
                raise SafetyError(f"❌ Path not found: {target}")
            items = _resolve_jacoco_inputs(target, ctx)
            out: list[str] = []
            all_methods: list[JacocoMethod] = []
            for label, xml_p, age_str, stale_warn in items:
                sec, meths = _format_jacoco_section(label, xml_p, age_str, stale_warn)
                out.extend(sec)
                out.append("")
                all_methods.extend(meths)

            # Worst 15 methods by CRAP (excluding <clinit> and lambdas from top table)
            ranked = sorted(
                [m for m in all_methods if m.name != "<clinit>" and not m.is_lambda],
                key=lambda m: (-m.crap_score, -m.total_complexity),
            )[:15]
            if ranked:
                out.append("Worst methods by CRAP score (top 15)")
                out.append(f"  {'method':<44}  {'line':>6}  {'branch':>6}  {'cx':>4}  {'CRAP':>6}")
                for m in ranked:
                    l_txt = f"{m.line_pct:.0f}%" if m.lines.total else "—"
                    b_txt = f"{m.branch_pct:.0f}%" if m.branch_pct is not None else "—"
                    out.append(
                        f"  {clip(m.short_signature, 44):<44}  {l_txt:>6}  {b_txt:>6}  {m.total_complexity:>4}  {m.crap_score:>6.1f}"
                    )

            out.append("\nNext")
            if target.is_dir():
                out.append("  1. " + call("testgap_find_gaps", repo_path=str(target)) + " — rank covered-but-unchecked test gaps")
            else:
                out.append("  1. " + call("testgap_read_mutations", path=None) + " — inspect PIT mutation results")
            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
    @_guarded
    async def testgap_read_mutations(path: str) -> str:
        """Read PIT `mutations.xml` and/or Descartes `methods.json` (or newest in a repo/folder).

        Args:
            path: Path to `mutations.xml`, `methods.json`, a `pit-reports` folder, or repository root inside TESTGAP_ALLOWED_ROOTS.
        """
        def _work() -> str:
            target = resolve_allowed(path, ctx.settings.allowed_roots)
            if not target.exists():
                raise SafetyError(f"❌ Path not found: {target}")
            pit_items, desc_items = _resolve_pit_inputs(target, ctx)
            out: list[str] = []

            for label, mut_p, age_str, stale_warn in pit_items:
                rep = parse_pit_xml(mut_p)
                t = rep.totals
                matrix_note = "full matrix" if rep.has_full_matrix else "no kill matrix (succeedingTests absent)"
                partial_note = ", partial (filtered targetClasses)" if rep.partial else ""
                out.append(f"🧬 PIT mutations — {label} ({mut_p.name}, {age_str}, {matrix_note}{partial_note})")
                out.append(f"  • Path: {mut_p}")
                if stale_warn:
                    out.append(f"  {stale_warn}")
                out.append(
                    f"  • Summary: {plural(t.total, 'mutant')} | detected {t.detected} "
                    f"({t.killed} killed, {t.timed_out} timed out, {t.memory_error} mem err, {t.run_error} run err) | "
                    f"survived {t.survived} | no coverage {t.no_coverage}"
                    + (f" | non-viable {t.non_viable}" if t.non_viable else "")
                )
                out.append(
                    f"  • Mutation score: {t.mutation_score_pct:.1f}% ({t.detected}/{t.viable}) | "
                    f"Test strength: {t.test_strength_pct:.1f}% ({t.detected}/{t.covered_viable})"
                )

                if rep.by_class:
                    out.append("\nPer-class scores")
                    out.append(f"  {'class':<40}  {'mut':>4}  {'det':>4}  {'surv':>4}  {'nocov':>5}  {'score':>6}  {'strength':>8}")
                    for cls, cs in sorted(rep.by_class.items(), key=lambda kv: (kv[1].test_strength_pct, -kv[1].survived)):
                        out.append(
                            f"  {clip(cls, 40):<40}  {cs.total:>4}  {cs.detected:>4}  {cs.survived:>4}  "
                            f"{cs.no_coverage:>5}  {cs.mutation_score_pct:>5.0f}%  {cs.test_strength_pct:>7.0f}%"
                        )

                if rep.survivors_by_mutator:
                    out.append("\nSurvivors by mutator")
                    for mname, cnt in rep.survivors_by_mutator.most_common():
                        out.append(f"  • {mname}: {cnt}")
                out.append("")

            for label, desc_p, age_str in desc_items:
                drep = parse_descartes_json(desc_p)
                pt = drep.pseudo_tested
                part = drep.partially_tested
                out.append(f"🧬 Descartes extreme mutations — {label} ({desc_p.name}, {age_str})")
                out.append(
                    f"  • Methods: {len(drep.methods)} total | {len(pt)} pseudo-tested | "
                    f"{len(part)} partially tested"
                )
                for dm in pt:
                    tests_txt = ", ".join(format_pit_test_name(x) for x in dm.tests[:3]) or "none"
                    out.append(f"  • PSEUDO-TESTED: {dm.display_signature} (tests: {tests_txt})")
                for dm in part:
                    out.append(f"  • PARTIALLY-TESTED: {dm.display_signature}")
                out.append("")

            out.append(f"ℹ️ {STATUS_LEGEND}")
            out.append("\nNext")
            if target.is_dir():
                out.append("  1. " + call("testgap_find_gaps", repo_path=str(target)) + " — rank gaps with coverage + mutations")
            else:
                out.append("  1. " + call("testgap_find_gaps", repo_path=None, mutations=str(target)) + " — rank gaps using this report")
            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
    @_guarded
    async def testgap_read_tests(path: str) -> str:
        """Read Surefire/Failsafe or Gradle `TEST-*.xml` reports: totals, slowest 10 tests, failures grouped by exception, skipped, and flaky.

        Args:
            path: Path to a `TEST-*.xml` file, a `surefire-reports` folder, or repository root inside TESTGAP_ALLOWED_ROOTS.
        """
        def _work() -> str:
            target = resolve_allowed(path, ctx.settings.allowed_roots)
            if not target.exists():
                raise SafetyError(f"❌ Path not found: {target}")
            files, stale_warn = _resolve_surefire_files(target, ctx)
            summary = parse_surefire_files(files)

            out = [
                f"🧪 Test execution summary ({plural(summary.files_read, 'suite file')})",
                f"  • Totals: {summary.total} tests | {summary.passed} passed | {summary.failures} failed | "
                f"{summary.errors} errors | {summary.skipped} skipped | {summary.time_sec:.2f}s"
                + (f" | {summary.flaky} flaky" if summary.flaky else ""),
            ]
            if stale_warn:
                out.append(f"  {stale_warn}")
            if not summary.is_green:
                out.append(
                    "  ⚠️ Test suite is NOT green — PIT mutation testing requires all tests to pass first; "
                    "existing mutation results may be unreliable."
                )

            by_type = summary.failing_by_type
            if by_type:
                out.append("\nFailures & errors by exception type")
                for exc_t, items in sorted(by_type.items()):
                    out.append(f"  • {exc_t} ({len(items)})")
                    for c in items[:10]:
                        msg = clip(c.message.replace("\n", " "), 90)
                        out.append(f"    - {c.classname}.{c.name}: {msg}")

            if summary.skipped_cases:
                out.append(f"\nSkipped tests ({len(summary.skipped_cases)})")
                for c in summary.skipped_cases[:15]:
                    reason = f" — {c.message}" if c.message else ""
                    out.append(f"  • {c.classname}.{c.name}{reason}")

            if summary.flaky_cases:
                out.append(f"\nFlaky tests ({len(summary.flaky_cases)})")
                for c in summary.flaky_cases[:10]:
                    out.append(f"  • {c.classname}.{c.name} ({c.failure_type})")

            if summary.slowest_10:
                out.append("\nSlowest tests (top 10)")
                for c in summary.slowest_10:
                    out.append(f"  • {c.time_sec:>6.3f}s  {c.classname}.{c.name}")

            out.append("\nNext")
            repo_guess = _infer_repo_root(target)
            out.append("  1. " + call("testgap_find_gaps", repo_path=repo_guess) + " — find covered-but-unchecked gaps")
            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)
