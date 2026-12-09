"""
Job inspection and cancellation MCP tools: `testgap_job_status` and `testgap_cancel_job`.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
from mcp.types import ToolAnnotations

from test_gap_mcp.hints import call, clip
from test_gap_mcp.jobs import TERMINAL_STATUSES
from test_gap_mcp.safety import SafetyError, _clamp, _guarded

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP
    from test_gap_mcp.context import GapContext

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)

_CANCEL_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


def register_job_tools(mcp: "FastMCP", ctx: "GapContext") -> None:
    """Register job status and cancellation tools."""

    # ============================================================
    # CATEGORY 5: Job Management (2 tools)
    # ============================================================

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
    @_guarded
    async def testgap_job_status(job_id: str = "", tail: int = 40) -> str:
        """Show status, parsed results, workcopy pom diff, and log tail for a job (or list recent jobs when `job_id` is empty).

        Args:
            job_id: Job id returned by `testgap_run_coverage` or `testgap_run_mutations`, or empty to list jobs.
            tail: Number of trailing log lines to show (0–200, default 40).
        """
        def _work() -> str:
            jm = ctx.job_manager
            if not job_id.strip():
                jobs = jm.list_jobs()
                if not jobs:
                    return (
                        "ℹ️ No background jobs recorded in TESTGAP_WORK_DIR.\n\n"
                        "Next\n"
                        "  1. " + call("testgap_run_coverage", repo_path=None) + " — run JaCoCo coverage on a repo copy"
                    )
                lines = [f"⏳ Background jobs ({len(jobs)})", f"  {'job_id':<20}  {'kind':<10}  {'status':<10}  {'created':<20}  repo"]
                for j in jobs[:20]:
                    lines.append(
                        f"  {j.job_id:<20}  {j.kind:<10}  {j.status:<10}  {j.created_utc:<20}  {clip(j.repo_path, 40)}"
                    )
                lines.append("\nNext")
                lines.append("  1. " + call("testgap_job_status", job_id=jobs[0].job_id) + " — inspect the newest job")
                return "\n".join(lines)

            rec = jm.get_job(job_id.strip())
            if rec is None:
                raise SafetyError(f"❌ Unknown job_id: {job_id!r}")

            icon = "✅" if rec.status == "succeeded" else ("❌" if rec.status in ("failed", "timed_out", "lost") else ("⚠️" if rec.status == "cancelled" else "⏳"))
            out = [
                f"{icon} Job `{rec.job_id}` ({rec.kind}) — {rec.status}",
                f"  • Source repo: {rec.repo_path}",
                f"  • Workcopy:    {rec.workcopy_path}",
                f"  • Created:     {rec.created_utc}"
                + (f" | Started: {rec.started_utc}" if rec.started_utc else "")
                + (f" | Finished: {rec.finished_utc}" if rec.finished_utc else ""),
            ]
            if rec.exit_code is not None:
                out.append(f"  • Exit code:   {rec.exit_code}")
            if rec.error:
                out.append(f"  • Error:       {rec.error}")
            for w in rec.warnings:
                out.append(f"  {w}" if w.startswith(("ℹ️", "⚠️", "❌", "✅")) else f"  ⚠️ {w}")

            res = rec.result or {}
            for w in res.get("warnings") or []:
                if w not in rec.warnings:
                    out.append(f"  {w}" if w.startswith(("ℹ️", "⚠️", "❌", "✅")) else f"  ⚠️ {w}")

            if rec.kind == "coverage" and res:
                reps = res.get("reports") or []
                if reps:
                    out.append("\nCoverage reports")
                    for rp in reps:
                        out.append(
                            f"  • {rp['module']}: line {rp['line_pct']}% ({rp['lines_covered']}/{rp['lines_total']}) — {rp['path']}"
                        )
                sf = res.get("surefire")
                if sf:
                    out.append(
                        f"  • Surefire: {sf['total']} tests ({sf['passed']} passed, {sf['failures']} failed, "
                        f"{sf['errors']} errors, {sf['skipped']} skipped)"
                    )

            if rec.kind == "mutations" and res:
                console = res.get("console") or {}
                if console.get("red_suite"):
                    out.append("\n❌ PIT aborted because the test suite is NOT green:")
                    for ft in console.get("failing_tests_from_log") or []:
                        out.append(f"  • {ft}")
                    for ft in res.get("surefire_failures") or []:
                        out.append(f"  • Surefire: {ft}")
                elif console:
                    out.append(
                        f"\nPIT console summary: generated {console.get('generated', '?')} | "
                        f"killed {console.get('killed', '?')} ({console.get('mutation_score_pct', '?')}%) | "
                        f"no coverage {console.get('no_coverage', '?')} | "
                        f"test strength {console.get('test_strength_pct', '?')}%"
                    )
                if res.get("report_paths"):
                    out.append("  • Reports: " + ", ".join(res["report_paths"]))
                if res.get("class_scores"):
                    out.append("\nPer-class mutation scores")
                    out.append(f"  {'class':<40}  {'mut':>4}  {'det':>4}  {'surv':>4}  {'score':>6}  {'strength':>8}")
                    for cs in res["class_scores"]:
                        out.append(
                            f"  {clip(cs['class'], 40):<40}  {cs['total']:>4}  {cs['detected']:>4}  "
                            f"{cs['survived']:>4}  {cs['mutation_score_pct']:>5.0f}%  {cs['test_strength_pct']:>7.0f}%"
                        )
                if res.get("descartes_pseudo_tested"):
                    out.append("  • Descartes pseudo-tested: " + ", ".join(res["descartes_pseudo_tested"]))
                if res.get("pom_diff"):
                    out.append("\nWorkcopy pom.xml edit:")
                    out.append("```diff")
                    out.append(res["pom_diff"])
                    out.append("```")

            tail_n = _clamp(tail, 0, 200, default=40)
            log_lines = jm.read_log_tail(rec.job_id, tail=tail_n)
            if log_lines:
                out.append(f"\nLog tail (last {len(log_lines)} lines of {rec.log_path})")
                out.extend(f"  {ln}" for ln in log_lines)

            out.append("\nNext")
            if rec.status in ("queued", "running"):
                out.append("  1. " + call("testgap_job_status", job_id=rec.job_id) + " — poll again")
                out.append("  2. " + call("testgap_cancel_job", job_id=rec.job_id) + " — stop this job")
            elif rec.status == "succeeded":
                out.append("  1. " + call("testgap_find_gaps", repo_path=rec.repo_path) + " — analyze updated reports")
            else:
                out.append("  1. Inspect the log tail above and fix failing tests before re-running.")
            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)

    @mcp.tool(annotations=_CANCEL_ANNOTATIONS)
    @_guarded
    async def testgap_cancel_job(job_id: str) -> str:
        """Cancel a queued or running background job (killing its entire subprocess tree).

        Args:
            job_id: Job id returned by `testgap_run_coverage` or `testgap_run_mutations`.
        """
        def _work() -> str:
            rec = ctx.job_manager.cancel_job(job_id.strip())
            icon = "⚠️" if rec.status == "cancelled" else "ℹ️"
            return (
                f"{icon} Job `{rec.job_id}` status: {rec.status}"
                + (f" ({rec.error})" if rec.error else "")
                + "\n\nNext\n"
                + "  1. " + call("testgap_job_status", job_id=rec.job_id) + " — inspect job details"
            )

        return await anyio.to_thread.run_sync(_work)
