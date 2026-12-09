"""
Report MCP tool: `testgap_report` (Markdown report from last `testgap_find_gaps` or `testgap_diff`).

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
from mcp.types import ToolAnnotations

from test_gap_mcp.discover import format_age
from test_gap_mcp.gaps import GapAnalysis, MethodGap, analyze_gaps
from test_gap_mcp.hints import call, plural
from test_gap_mcp.redact import redact_text
from test_gap_mcp.safety import _guarded, resolve_allowed
from test_gap_mcp.suggest import generate_test_suggestions

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP
    from test_gap_mcp.context import GapContext

_REPORT_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=False,
)


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", (text or "test-gap-report").strip().lower()).strip("-")
    return cleaned[:48] or "test-gap-report"


def register_out_tools(mcp: "FastMCP", ctx: "GapContext") -> None:
    """Register the Markdown report MCP tool."""

    # ============================================================
    # CATEGORY 6: Report Output (1 tool)
    # ============================================================

    @mcp.tool(annotations=_REPORT_ANNOTATIONS)
    @_guarded
    async def testgap_report(
        repo_path: str,
        title: str = "",
        save: bool = False,
    ) -> str:
        """Render (and optionally save under TESTGAP_REPORT_DIR) a Markdown test-gap report from the last `testgap_find_gaps` or `testgap_diff` run.

        Args:
            repo_path: Repository folder inside TESTGAP_ALLOWED_ROOTS.
            title: Optional Markdown report heading (defaults to repository name).
            save: When True, writes `<TESTGAP_REPORT_DIR>/<UTC>-<slug>.md` and returns the path.
        """
        def _work() -> str:
            repo_root = resolve_allowed(repo_path, ctx.settings.allowed_roots)
            last = ctx.last_analysis
            if last and Path(last.get("repo_path", "")).resolve() == repo_root.resolve():
                analysis: GapAnalysis = last["analysis"]
                mode = str(last.get("mode", "find_gaps"))
            else:
                analysis = analyze_gaps(repo_root, ctx)
                mode = "find_gaps"

            ts_now = datetime.now(tz=timezone.utc)
            rep_title = title.strip() or f"Test Gap Report: {repo_root.name}"

            cov_str = f"{analysis.overall_line_cov_pct:.0f}%" if analysis.overall_line_cov_pct is not None else "n/a"
            str_str = f"{analysis.overall_test_strength_pct:.0f}%" if analysis.overall_test_strength_pct is not None else "n/a"

            md: list[str] = [
                f"# {rep_title}",
                "",
                f"**Generated (UTC):** {ts_now.strftime('%Y-%m-%d %H:%M:%S UTC')}",
                f"**Repository:** `{repo_root}`",
                "",
                "## Summary Metrics",
                f"- **Coverage vs. Test Strength:** {cov_str} of lines run by tests; {str_str} of the behaviour checked",
                f"- **Line coverage:** {analysis.overall_lines_covered}/{analysis.overall_lines_total} ({cov_str})",
                f"- **Mutation test strength:** {analysis.overall_mutants_detected}/{analysis.overall_mutants_covered} covered mutants detected ({str_str})",
                f"- **Trivial methods excluded:** {analysis.trivial_excluded}",
            ]
            if analysis.fully_checked:
                md.append(f"- **Fully checked:** {', '.join(analysis.fully_checked[:10])}")

            if mode == "diff" and last is not None:
                md.extend([
                    "",
                    "## Branch Diff Scope",
                    f"- **Range:** `{last.get('base_ref', '')}` .. `{last.get('head_ref', '')}` (merge-base `{str(last.get('merge_base', ''))[:7]}`)",
                    f"- **Changed lines covered:** {last.get('changed_lines_covered', 'n/a')}",
                    f"- **Mutants on changed lines:** {last.get('mutants_on_changed_lines', 0)}, survived: {last.get('survived_on_changed_lines', 0)}",
                ])
                target_gaps: list[MethodGap] = list(last.get("diff_gaps") or [])
            else:
                target_gaps = list(analysis.gaps)

            # Gaps by kind
            md.extend(["", "## Gaps by Kind"])
            for kind, desc in (
                ("G1", "Covered but not checked"),
                ("G2", "Partly checked"),
                ("G3", "Not run and risky"),
            ):
                k_items = [g for g in target_gaps if g.kind == kind]
                md.append(f"### {kind} — {desc} ({len(k_items)})")
                if not k_items:
                    md.append("- None.")
                else:
                    for g in k_items:
                        md.append(
                            f"- `{g.signature}` — risk `{g.risk_score:.1f}`, line cov `{g.line_cov_pct:.0f}%`, "
                            f"mutants `{g.mutants_survived}/{g.mutants_covered}` survived, CRAP `{g.crap_score:.1f}`"
                        )

            # Top 10 with suggested tests
            top10 = target_gaps[:10]
            md.extend(["", "## Top 10 Gaps & Suggested Tests"])
            if not top10:
                md.append("- No gaps ranked.")
            else:
                sug_cache: dict[tuple[str, str], str] = {}
                for idx, g in enumerate(top10, start=1):
                    md.append(f"### {idx}. `{g.signature}` ({g.kind}, risk {g.risk_score:.1f})")
                    if g.kind == "G3":
                        missed = max(0, g.lines_total - g.lines_covered)
                        md.append(
                            f"- **Uncovered & risky:** {g.line_cov_pct:.0f}% line coverage "
                            f"({missed} missed lines, complexity {g.complexity}, CRAP {g.crap_score:.1f}) — add unit tests covering all branches."
                        )
                    if g.ran_by_tests:
                        md.append(f"- **Ran by:** {', '.join(g.ran_by_tests[:5])}")
                    if g.surviving_details:
                        md.append("- **Unchecked behaviour:**")
                        for ln, meaning, _idea in g.surviving_details[:5]:
                            md.append(f"  - Line {ln}: {meaning}")
                    if g.kind in ("G1", "G2") and g.mutants_survived > 0:
                        key = (g.class_fqcn, g.method_name)
                        if key not in sug_cache:
                            try:
                                plan = generate_test_suggestions(repo_root, g.class_fqcn, ctx, method=g.method_name)
                                if plan.suggestions:
                                    s0 = plan.suggestions[0]
                                    sug_cache[key] = f"Suggested test `{s0.test_name}` in `{plan.test_file_path.name}`:\n```java\n{s0.code}\n```"
                                else:
                                    sug_cache[key] = ""
                            except Exception:
                                sug_cache[key] = ""
                        if sug_cache[key]:
                            md.append("")
                            md.append(sug_cache[key])
                    md.append("")

            # Test smells (G4)
            smells = [s for s in analysis.test_scan.smells if s[1] != "sleep"]
            md.extend(["## Test Smells (G4)"])
            if not smells:
                md.append("- No G4 test smells detected.")
            else:
                for tm, _kind, msg, ln in smells[:20]:
                    md.append(f"- `{tm.qualified_name}` (line {ln}): {msg}")

            # How it was measured
            md.extend([
                "",
                "## How It Was Measured",
                f"- **Tool versions:** `jacoco-maven-plugin:{ctx.settings.jacoco_version}`, "
                f"`pitest-maven:{ctx.settings.pit_version}`, `pitest-junit5-plugin:{ctx.settings.pit_junit5_version}`, "
                f"`descartes:{ctx.settings.descartes_version}`",
                f"- **Settings:** `TESTGAP_MIN_MUTANTS={ctx.settings.min_mutants}`, `TESTGAP_EXCLUDE_TRIVIAL={str(ctx.settings.exclude_trivial).lower()}`",
            ])
            for mr in analysis.discovered.modules:
                if mr.jacoco is not None:
                    stale_tag = f" (STALE: {mr.jacoco.staleness.warning})" if mr.jacoco.staleness.stale else ""
                    md.append(f"- **JaCoCo ({mr.module.name}):** `{mr.jacoco.path}` ({format_age(mr.jacoco.mtime)}){stale_tag}")
                if mr.pit is not None:
                    stale_tag = f" (STALE: {mr.pit.staleness.warning})" if mr.pit.staleness.stale else ""
                    md.append(f"- **PIT ({mr.module.name}):** `{mr.pit.path}` ({format_age(mr.pit.mtime)}){stale_tag}")
                if mr.descartes is not None:
                    md.append(f"- **Descartes ({mr.module.name}):** `{mr.descartes.path}` ({format_age(mr.descartes.mtime)})")
            for w in analysis.warnings:
                md.append(f"- {w}")

            report_md = redact_text("\n".join(md))

            saved_banner = ""
            if save:
                rdir = ctx.settings.report_dir
                rdir.mkdir(parents=True, exist_ok=True)
                fname = f"{ts_now.strftime('%Y%m%d-%H%M%SZ')}-{_slugify(rep_title)}.md"
                out_path = rdir / fname
                out_path.write_text(report_md, encoding="utf-8")
                saved_banner = f"✅ Saved Markdown report to {out_path}\n\n"

            return (
                f"{saved_banner}{report_md}\n\n"
                "Next\n"
                "  1. " + call("testgap_find_gaps", repo_path=str(repo_root)) + " — re-check gaps after adding tests"
            )

        return await anyio.to_thread.run_sync(_work)
