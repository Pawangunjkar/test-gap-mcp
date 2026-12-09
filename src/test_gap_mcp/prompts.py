"""
MCP workflow prompts for test-gap analysis, pre-merge review, class improvement, and first run.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP
    from test_gap_mcp.context import GapContext


def register_prompts(mcp: "FastMCP", ctx: "GapContext") -> None:
    """Register the 4 test-gap MCP prompts."""
    _ = ctx

    @mcp.prompt(
        name="testgap_find_weak_tests",
        description="Find covered Java methods whose tests run the code without checking its results, and propose fixes.",
    )
    def testgap_find_weak_tests(repo_path: str = "<repo path>") -> str:
        return (
            "Follow this test-gap workflow:\n"
            f"1. Call `testgap_find_gaps(repo_path={repo_path!r})` to combine JaCoCo coverage, PIT/Descartes mutations, and static test smells.\n"
            "2. Focus on `G1` (covered but not checked) and high-risk `G2` (partly checked) methods, plus `G4` weak tests (`isNotNull`-only, empty catch, no assertions).\n"
            f"3. Call `testgap_method(repo_path={repo_path!r}, class_name=..., method=...)` on the top gap to see line-by-line coverage and surviving mutants.\n"
            f"4. Call `testgap_suggest_tests(repo_path={repo_path!r}, class_name=..., method=...)` for concrete JUnit test methods in the repo's style.\n"
            f"5. Finish with `testgap_report(repo_path={repo_path!r}, save=True)`."
        )

    @mcp.prompt(
        name="testgap_before_merge",
        description="Check a branch's changed Java lines for uncovered lines and surviving mutants before merging.",
    )
    def testgap_before_merge(repo_path: str = "<repo path>", base_ref: str = "main") -> str:
        return (
            "Follow this pre-merge verification plan:\n"
            f"1. Call `testgap_diff(repo_path={repo_path!r}, base_ref={base_ref!r}, head_ref='HEAD')` to scope coverage and mutants to changed `.java` lines.\n"
            "2. Check for stale reports (`⚠️`) and re-run `testgap_run_coverage` / `testgap_run_mutations` on changed classes if needed.\n"
            f"3. For each method listed under 'Methods to fix before merge', call `testgap_suggest_tests(repo_path={repo_path!r}, class_name=..., method=...)`.\n"
            f"4. Save the pre-merge summary with `testgap_report(repo_path={repo_path!r}, save=True)`."
        )

    @mcp.prompt(
        name="testgap_improve_class",
        description="Inspect one Java class in depth, add suggested tests, and verify mutants are killed.",
    )
    def testgap_improve_class(
        repo_path: str = "<repo path>",
        class_name: str = "<fully qualified class name>",
    ) -> str:
        return (
            "Follow this class-hardening loop:\n"
            f"1. Call `testgap_suggest_tests(repo_path={repo_path!r}, class_name={class_name!r})` to get style-matched tests for every surviving mutant.\n"
            f"2. Call `testgap_method(repo_path={repo_path!r}, class_name={class_name!r}, method=...)` to check line coverage (`✔`/`◐`/`✘`) and `succeedingTests`.\n"
            "3. Fill in the marked `/* FILL IN: ... */` expected values from the business requirement and add the tests to the test class.\n"
            f"4. Call `testgap_run_mutations(repo_path={repo_path!r}, target_classes={class_name!r})` and `testgap_job_status` to confirm the targeted mutants are now `KILLED`."
        )

    @mcp.prompt(
        name="testgap_first_run",
        description="First-time setup when a repository has no JaCoCo or PIT reports yet.",
    )
    def testgap_first_run(repo_path: str = "<repo path>") -> str:
        return (
            "No JaCoCo or PIT reports exist yet — follow these steps in order:\n"
            "1. Call `testgap_check_environment()` to verify `java`, `mvn`, `TESTGAP_ALLOW_BUILD`, and cached `~/.m2` plugins.\n"
            "2. Ensure `TESTGAP_ALLOW_BUILD=true` (Maven runs only on an isolated copy under `TESTGAP_WORK_DIR`).\n"
            f"3. Call `testgap_run_coverage(repo_path={repo_path!r})` and poll `testgap_job_status(job_id=...)` (check for any Surefire `argLine` warning).\n"
            f"4. Call `testgap_run_mutations(repo_path={repo_path!r}, target_classes='<package.glob.*>')` on your target package and poll `testgap_job_status`.\n"
            f"5. Call `testgap_find_gaps(repo_path={repo_path!r})` to rank the discovered gaps."
        )
