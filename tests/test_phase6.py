"""
Phase 6 gate tests: Output Hygiene (13.5 #14), Server Registration (13.5 #15),
and `testgap_report` + Prompts.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from helpers import make_git_repo  # noqa: E402
from test_gap_mcp import server  # noqa: E402
from test_gap_mcp.context import Settings  # noqa: E402
from test_gap_mcp.hints import call, clip, plural  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
REAL = FIXTURES / "real"
SAMPLE = FIXTURES / "projects" / "shop-pricing"

PLACEHOLDER = re.compile(r"=\.\.\.|='\.\.\.'|evidence='evidence'")

EXPECTED_TOOLS = {
    "testgap_check_environment",
    "testgap_read_coverage",
    "testgap_read_mutations",
    "testgap_read_tests",
    "testgap_find_gaps",
    "testgap_uncovered",
    "testgap_scan_tests",
    "testgap_method",
    "testgap_diff",
    "testgap_suggest_tests",
    "testgap_run_coverage",
    "testgap_run_mutations",
    "testgap_job_status",
    "testgap_cancel_job",
    "testgap_report",
}

EXPECTED_PROMPTS = {
    "testgap_find_weak_tests",
    "testgap_before_merge",
    "testgap_improve_class",
    "testgap_first_run",
}


@pytest.fixture
def sample_with_real_reports(tmp_path: Path) -> Path:
    repo = tmp_path / "shop-pricing"
    shutil.copytree(SAMPLE, repo)
    j_dst = repo / "pricing" / "target" / "site" / "jacoco" / "jacoco.xml"
    j_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REAL / "pricing-jacoco.xml", j_dst)

    p_dst = repo / "pricing" / "target" / "pit-reports" / "mutations.xml"
    p_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REAL / "pricing-mutations-defaults-matrix.xml", p_dst)

    sf_dst = repo / "pricing" / "target" / "surefire-reports"
    sf_dst.mkdir(parents=True, exist_ok=True)
    for f in (REAL / "surefire").glob("pricing-TEST-*.xml"):
        shutil.copy2(f, sf_dst / f.name.removeprefix("pricing-"))

    now = time.time()
    os.utime(j_dst, (now, now))
    os.utime(p_dst, (now, now))
    return repo


@pytest.fixture
def tools(tmp_path: Path):
    orig_settings = server.ctx.settings
    orig_jm = server.ctx._job_manager
    orig_last = server.ctx.last_analysis
    server.ctx.settings = Settings(
        allowed_roots=(tmp_path.resolve(), FIXTURES.resolve()),
        work_dir=(tmp_path / "work").resolve(),
        report_dir=(tmp_path / "reports").resolve(),
        allow_build=False,
    )
    server.ctx.reset_job_manager()
    server.ctx.source_indexes.clear()

    def run(name: str, **args) -> str:
        return asyncio.run(server.mcp._tool_manager.get_tool(name).fn(**args))

    try:
        yield run
    finally:
        server.ctx.settings = orig_settings
        server.ctx._job_manager = orig_jm
        server.ctx.last_analysis = orig_last


# ------------------------------------------------------------------ 15. Registration

def test_server_registers_exact_15_tools_4_prompts_and_resource():
    tools_list = asyncio.run(server.mcp.list_tools())
    tool_names = {t.name for t in tools_list}
    assert len(tools_list) == 15
    assert tool_names == EXPECTED_TOOLS

    for t in tools_list:
        assert t.description and "Args:" in t.description, f"{t.name} missing Args: docstring"
        assert t.annotations is not None, f"{t.name} missing ToolAnnotations"

    prompts_list = asyncio.run(server.mcp.list_prompts())
    prompt_names = {p.name for p in prompts_list}
    assert len(prompts_list) == 4
    assert prompt_names == EXPECTED_PROMPTS

    resources_list = asyncio.run(server.mcp.list_resources())
    uris = {str(r.uri) for r in resources_list}
    assert "testgap://mutators" in uris


# ------------------------------------------------------------------ 14. Output hygiene

def test_next_lines_have_no_placeholders_across_all_tools(sample_with_real_reports: Path, tmp_path: Path, tools):
    git_repo = make_git_repo(tmp_path / "git", copy_real_reports=True)
    calls = [
        ("testgap_check_environment", {}),
        ("testgap_read_coverage", {"path": str(REAL / "pricing-jacoco.xml")}),
        ("testgap_read_mutations", {"path": str(REAL / "pricing-mutations-defaults-matrix.xml")}),
        ("testgap_read_tests", {"path": str(REAL / "surefire")}),
        ("testgap_find_gaps", {"repo_path": str(sample_with_real_reports)}),
        ("testgap_uncovered", {"repo_path": str(sample_with_real_reports)}),
        ("testgap_scan_tests", {"repo_path": str(sample_with_real_reports)}),
        (
            "testgap_method",
            {
                "repo_path": str(sample_with_real_reports),
                "class_name": "com.acme.pricing.PriceCalculator",
                "method": "applyDiscount",
            },
        ),
        ("testgap_diff", {"repo_path": str(git_repo), "base_ref": "main"}),
        (
            "testgap_suggest_tests",
            {
                "repo_path": str(sample_with_real_reports),
                "class_name": "com.acme.pricing.PriceCalculator",
                "method": "applyDiscount",
            },
        ),
        ("testgap_job_status", {}),
        ("testgap_report", {"repo_path": str(sample_with_real_reports)}),
    ]
    for name, kwargs in calls:
        out = tools(name, **kwargs)
        assert "Next" in out, f"{name} missing Next section"
        next_sec = out.split("Next", 1)[1]
        assert not PLACEHOLDER.search(next_sec), f"Placeholder in {name} Next section:\n{next_sec}"


def test_plural_and_clip_and_call_helpers():
    assert plural(1, "mutant") == "1 mutant"
    assert plural(2, "mutant") == "2 mutants"
    assert plural(0, "source file") == "0 source files"
    assert clip("com.acme.pricing.VeryLongClassNameForTestingAlignment", 24).endswith("…")
    assert len(clip("com.acme.pricing.VeryLongClassNameForTestingAlignment", 24)) == 24
    assert "coverage" not in call("testgap_find_gaps", repo_path="r", coverage=None)
    assert call("testgap_run_mutations", repo_path="r", target_classes=None) == (
        "testgap_run_mutations(repo_path='r', target_classes=<class glob e.g. com.acme.*>)"
    )


# ------------------------------------------------------------------ Report tool

def test_report_tool_renders_markdown_and_saves_file(sample_with_real_reports: Path, tools):
    tools("testgap_find_gaps", repo_path=str(sample_with_real_reports))
    rep_out = tools("testgap_report", repo_path=str(sample_with_real_reports), title="Shop Pricing Audit", save=True)
    assert "✅ Saved Markdown report to " in rep_out
    assert "# Shop Pricing Audit" in rep_out
    assert "of lines run by tests;" in rep_out
    assert "of the behaviour checked" in rep_out
    assert "## Top 10 Gaps & Suggested Tests" in rep_out
    assert "## Test Smells (G4)" in rep_out
    assert "## How It Was Measured" in rep_out

    saved_path = Path(rep_out.split("✅ Saved Markdown report to ", 1)[1].splitlines()[0].strip())
    assert saved_path.is_file()
    assert saved_path.parent == server.ctx.settings.report_dir
