"""
Opt-in background Maven execution tools: `testgap_run_coverage` and `testgap_run_mutations`.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import anyio
from mcp.types import ToolAnnotations

from test_gap_mcp.hints import call
from test_gap_mcp.jobs import make_job_id
from test_gap_mcp.runners import (
    estimate_mutant_count,
    prepare_coverage_spec,
    prepare_mutations_spec,
    summarize_coverage_job,
    summarize_mutations_job,
    validate_module_arg,
    validate_target_expr,
)
from test_gap_mcp.safety import _guarded, resolve_allowed
from test_gap_mcp.workcopy import cleanup_old_workcopies, create_workcopy

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP
    from test_gap_mcp.context import GapContext

_BUILD_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=True,
)

_BUILD_DISABLED_MSG = (
    "ℹ️ Running Maven is off. Set TESTGAP_ALLOW_BUILD=true to let this server run tests on a copy "
    "of the repository (runs the project's plugins and tests)."
)


def register_run_tools(mcp: "FastMCP", ctx: "GapContext") -> None:
    """Register opt-in Maven coverage & mutation run tools."""

    # ============================================================
    # CATEGORY 4: Maven Run Tools (2 tools)
    # ============================================================

    @mcp.tool(annotations=_BUILD_ANNOTATIONS)
    @_guarded
    async def testgap_run_coverage(repo_path: str, module: str = "") -> str:
        """Run JaCoCo coverage (`prepare-agent test report`) as a background job on a copy of the repository.

        Requires `TESTGAP_ALLOW_BUILD=true`. Never modifies the source repository.

        Args:
            repo_path: Repository folder inside TESTGAP_ALLOWED_ROOTS.
            module: Optional Maven module name (`-pl <module> -am`).
        """
        def _work() -> str:
            if not ctx.settings.allow_build:
                return _BUILD_DISABLED_MSG
            repo_root = resolve_allowed(repo_path, ctx.settings.allowed_roots)
            mod_clean = validate_module_arg(module)
            job_id = make_job_id()
            workcopy_root = create_workcopy(repo_root, job_id, ctx)
            cleanup_old_workcopies(ctx.settings.work_dir, ctx.settings.keep_workcopies)

            # Preflight spec so argLine warnings appear right away
            spec = prepare_coverage_spec(workcopy_root, ctx, module=mod_clean)
            rec = ctx.job_manager.submit_subprocess(
                job_id=job_id,
                kind="coverage",
                repo_path=str(repo_root),
                workcopy_path=str(workcopy_root),
                prepare=lambda _r: spec,
                on_finish=lambda r: summarize_coverage_job(workcopy_root, r, ctx, module=mod_clean),
                timeout=ctx.settings.build_timeout,
            )

            out = [
                f"⏳ Started JaCoCo coverage job `{rec.job_id}` (status: {rec.status})",
                f"  • Source repo (untouched): {repo_root}",
                f"  • Workcopy: {workcopy_root}",
                f"  • Log file: {rec.log_path}",
            ]
            for w in spec.warnings:
                out.append(f"  {w}" if w.startswith(("ℹ️", "⚠️", "❌", "✅")) else f"  ⚠️ {w}")
            out.append("\nNext")
            out.append("  1. " + call("testgap_job_status", job_id=rec.job_id) + " — check progress and parsed coverage summary")
            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)

    @mcp.tool(annotations=_BUILD_ANNOTATIONS)
    @_guarded
    async def testgap_run_mutations(
        repo_path: str,
        target_classes: str,
        target_tests: str = "",
        module: str = "",
        engine: str = "gregor",
        mutators: str = "DEFAULTS",
        all: bool = False,
    ) -> str:
        """Run PIT (or Descartes) mutation testing as a background job on a copy of the repository.

        Requires `TESTGAP_ALLOW_BUILD=true`. Refuses `target_classes='*'` unless `all=True`.
        Injects `pitest-maven` only into the workcopy's `pom.xml` when absent.

        Args:
            repo_path: Repository folder inside TESTGAP_ALLOWED_ROOTS.
            target_classes: Required class glob (e.g. `com.acme.pricing.*` or `com.acme.pricing.PriceCalculator`).
            target_tests: Optional test class glob to narrow execution.
            module: Optional Maven module name (`-pl <module>`).
            engine: Mutation engine: `gregor` (default) or `descartes`.
            mutators: PIT mutator group for Gregor (`DEFAULTS`, `STRONGER`, etc.).
            all: Set True to allow `target_classes='*'` (slow on large repos).
        """
        def _work() -> str:
            if not ctx.settings.allow_build:
                return _BUILD_DISABLED_MSG
            repo_root = resolve_allowed(repo_path, ctx.settings.allowed_roots)
            tc = validate_target_expr(target_classes, "target_classes")
            mod_clean = validate_module_arg(module)

            if tc in ("*", "*.*") and not all:
                est, est_note = estimate_mutant_count(repo_root, ctx, module=mod_clean)
                return (
                    f"❌ Refusing `target_classes={tc!r}` without `all=True`: mutating every class can take hours "
                    f"(estimated ~{est:,} mutants; {est_note}).\n"
                    "Narrow `target_classes` to a package/class (e.g. `com.acme.pricing.*`), or pass `all=True` if intended.\n\n"
                    "Next\n"
                    "  1. " + call("testgap_run_mutations", repo_path=str(repo_root), target_classes=None)
                )

            job_id = make_job_id()
            workcopy_root = create_workcopy(repo_root, job_id, ctx)
            cleanup_old_workcopies(ctx.settings.work_dir, ctx.settings.keep_workcopies)

            spec, pom_diff = prepare_mutations_spec(
                workcopy_root,
                ctx,
                target_classes=tc,
                target_tests=target_tests,
                module=mod_clean,
                engine=engine,
                mutators=mutators,
            )

            rec = ctx.job_manager.submit_subprocess(
                job_id=job_id,
                kind="mutations",
                repo_path=str(repo_root),
                workcopy_path=str(workcopy_root),
                prepare=lambda _r: spec,
                on_finish=lambda r: summarize_mutations_job(
                    workcopy_root, r, ctx, module=mod_clean, pom_diff=pom_diff
                ),
                timeout=ctx.settings.build_timeout,
            )

            out = [
                f"⏳ Started PIT ({engine}) mutation job `{rec.job_id}` (status: {rec.status})",
                f"  • Source repo (untouched): {repo_root}",
                f"  • Workcopy: {workcopy_root}",
                f"  • Target classes: {tc}" + (f" | Target tests: {target_tests}" if target_tests else ""),
                f"  • Log file: {rec.log_path}",
            ]
            if pom_diff:
                out.append("\nWorkcopy pom.xml edit (minimal):")
                out.append("```diff")
                out.append(pom_diff)
                out.append("```")
            out.append("\nNext")
            out.append("  1. " + call("testgap_job_status", job_id=rec.job_id) + " — wait for mutation results")
            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)
