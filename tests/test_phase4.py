"""
Phase 4 gate tests: Runners & POM injection (13.5 #12), Build-gate & Repo Integrity (13.5 #13),
and Maven integration runs when `TESTGAP_IT_MAVEN=1` (13.5 #16 part 1).

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from test_gap_mcp import server  # noqa: E402
from test_gap_mcp.context import GapContext, Settings  # noqa: E402
from test_gap_mcp.runners import (  # noqa: E402
    inject_pit_into_workcopy_pom,
    parse_pit_console_summary,
    prepare_coverage_spec,
    prepare_mutations_spec,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
REAL = FIXTURES / "real"
SAMPLE = FIXTURES / "projects" / "shop-pricing"


def _tree_hashes(root: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            hashes[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return hashes


@pytest.fixture
def tools(tmp_path: Path):
    orig_settings = server.ctx.settings
    orig_jm = server.ctx._job_manager
    orig_last = server.ctx.last_analysis

    def make_runner(*, allow_build: bool = False):
        server.ctx.settings = Settings(
            allowed_roots=(tmp_path.resolve(), SAMPLE.resolve(), REAL.resolve()),
            work_dir=(tmp_path / "work").resolve(),
            report_dir=(tmp_path / "reports").resolve(),
            allow_build=allow_build,
            maven_offline=False,
        )
        server.ctx.reset_job_manager()

        def run(name: str, **args) -> str:
            return asyncio.run(server.mcp._tool_manager.get_tool(name).fn(**args))

        return run

    try:
        yield make_runner
    finally:
        server.ctx.settings = orig_settings
        server.ctx._job_manager = orig_jm
        server.ctx.last_analysis = orig_last


# ------------------------------------------------------------------ 12. Runners

def test_pom_injection_is_minimal_and_rest_byte_identical(tmp_path: Path):
    pom_src = SAMPLE / "pricing" / "pom.xml"
    pom_copy = tmp_path / "pom.xml"
    shutil.copy2(pom_src, pom_copy)
    before_bytes = pom_copy.read_bytes()

    ctx = GapContext(settings=Settings(allowed_roots=(tmp_path.resolve(),), work_dir=(tmp_path / "work").resolve()))
    diff = inject_pit_into_workcopy_pom(pom_copy, ctx, uses_junit5=True, engine="gregor")
    assert "+            <plugin>" in diff
    assert "pitest-maven" in diff
    assert "pitest-junit5-plugin" in diff

    after_text = pom_copy.read_bytes().decode("utf-8")
    before_text = before_bytes.decode("utf-8")
    # Every line from original must still be present in exact order
    before_lines = before_text.splitlines()
    after_lines = after_text.splitlines()
    it = iter(after_lines)
    for ln in before_lines:
        assert any(a == ln for a in it), f"Original line altered or dropped: {ln!r}"
    # CRLF vs LF preserved
    assert ("\r\n" in after_text) == ("\r\n" in before_text)


def test_runners_commands_argline_warning_and_star_refusal(tmp_path: Path, tools):
    repo = tmp_path / "shop-pricing"
    shutil.copytree(SAMPLE, repo)
    ctx = GapContext(
        settings=Settings(
            allowed_roots=(tmp_path.resolve(),),
            work_dir=(tmp_path / "work").resolve(),
            allow_build=True,
        )
    )

    # argLine warning on billing, clean on pricing
    spec_bill = prepare_coverage_spec(repo, ctx, module="billing")
    assert any("@{argLine}" in w for w in spec_bill.warnings)
    assert "org.jacoco:jacoco-maven-plugin:" in " ".join(spec_bill.command)
    assert "-pl" in spec_bill.command and "billing" in spec_bill.command

    spec_price = prepare_coverage_spec(repo, ctx, module="pricing")
    assert not [w for w in spec_price.warnings if "argLine" in w]

    # Gregor vs Descartes commands
    repo_g = tmp_path / "repo-g"
    shutil.copytree(SAMPLE, repo_g)
    spec_g, diff_g = prepare_mutations_spec(
        repo_g, ctx, target_classes="com.acme.pricing.*", module="pricing", engine="gregor", mutators="STRONGER"
    )
    cmd_g = " ".join(spec_g.command)
    assert "pitest-maven:" in cmd_g
    assert "-Dmutators=STRONGER" in cmd_g
    assert "-DoutputFormats=XML,HTML" in cmd_g
    assert "-DfullMutationMatrix=true" in cmd_g
    assert "pitest-junit5-plugin" in diff_g

    repo_d = tmp_path / "repo-d"
    shutil.copytree(SAMPLE, repo_d)
    spec_d, diff_d = prepare_mutations_spec(
        repo_d, ctx, target_classes="com.acme.pricing.*", module="pricing", engine="descartes"
    )
    cmd_d = " ".join(spec_d.command)
    assert "-DoutputFormats=XML,METHODS" in cmd_d
    assert "-Dmutators=" not in cmd_d
    assert "<mutationEngine>descartes</mutationEngine>" in diff_d
    assert "descartes" in diff_d

    # Build disabled refuses cleanly
    run_off = tools(allow_build=False)
    refused_cov = run_off("testgap_run_coverage", repo_path=str(repo))
    assert "TESTGAP_ALLOW_BUILD=true" in refused_cov
    refused_mut = run_off("testgap_run_mutations", repo_path=str(repo), target_classes="com.acme.pricing.*")
    assert "TESTGAP_ALLOW_BUILD=true" in refused_mut

    # target_classes='*' refused without all=True
    run_on = tools(allow_build=True)
    star_out = run_on("testgap_run_mutations", repo_path=str(repo), target_classes="*")
    assert "Refusing" in star_out
    assert "all=True" in star_out


def test_pit_console_parser_on_real_logs():
    s_def = parse_pit_console_summary((REAL / "pricing-pit-defaults-matrix.log").read_text(encoding="utf-8"))
    assert s_def["generated"] == 44
    assert s_def["killed"] == 12
    assert s_def["mutation_score_pct"] == 27
    assert s_def["no_coverage"] == 21
    assert s_def["test_strength_pct"] == 52

    s_fail = parse_pit_console_summary((REAL / "pit-failing-test.log").read_text(encoding="utf-8"))
    assert s_fail.get("red_suite") is True
    assert any("BrokenTest" in t for t in s_fail.get("failing_tests_from_log", []))


def test_sample_project_hashes_unchanged_after_read_tools(tools):
    before = _tree_hashes(SAMPLE)
    run_off = tools(allow_build=False)
    run_off("testgap_read_coverage", path=str(REAL / "pricing-jacoco.xml"))
    run_off("testgap_read_mutations", path=str(REAL / "pricing-mutations-defaults-matrix.xml"))
    run_off("testgap_scan_tests", repo_path=str(SAMPLE))
    run_off("testgap_find_gaps", repo_path=str(SAMPLE), coverage=str(REAL / "pricing-jacoco.xml"), mutations=str(REAL / "pricing-mutations-defaults-matrix.xml"))
    after = _tree_hashes(SAMPLE)
    assert before == after


# ------------------------------------------------------------------ Integration (Maven)

@pytest.mark.skipif(os.environ.get("TESTGAP_IT_MAVEN") != "1", reason="Set TESTGAP_IT_MAVEN=1 to run live Maven integration tests")
def test_integration_real_coverage_and_mutation_runs_on_copy(tmp_path: Path, tools, monkeypatch):
    jdk25 = Path(r"C:\Program Files\Java\jdk-25")
    if jdk25.is_dir():
        monkeypatch.setenv("JAVA_HOME", str(jdk25))

    repo = tmp_path / "shop-pricing"
    shutil.copytree(SAMPLE, repo)
    before = _tree_hashes(repo)

    run_on = tools(allow_build=True)

    # 1. Coverage run on pricing
    cov_start = run_on("testgap_run_coverage", repo_path=str(repo), module="pricing")
    assert "Started JaCoCo coverage job" in cov_start
    cov_job_id = cov_start.split("`", 2)[1]
    rec_cov = server.ctx.job_manager.wait_for_job(cov_job_id, timeout=180)
    assert rec_cov is not None and rec_cov.status == "succeeded", rec_cov.error if rec_cov else "missing"

    cov_status = run_on("testgap_job_status", job_id=cov_job_id)
    assert "Coverage reports" in cov_status
    assert "pricing:" in cov_status

    # 2. Mutation run on pricing PriceCalculator
    mut_start = run_on(
        "testgap_run_mutations",
        repo_path=str(repo),
        target_classes="com.acme.pricing.PriceCalculator",
        target_tests="com.acme.pricing.PriceCalculatorTest",
        module="pricing",
    )
    assert "Started PIT (gregor) mutation job" in mut_start
    mut_job_id = mut_start.split("`", 2)[1]
    rec_mut = server.ctx.job_manager.wait_for_job(mut_job_id, timeout=240)
    assert rec_mut is not None and rec_mut.status == "succeeded", rec_mut.error if rec_mut else "missing"

    mut_status = run_on("testgap_job_status", job_id=mut_job_id)
    assert "PIT console summary:" in mut_status
    assert "com.acme.pricing.PriceCalculator" in mut_status

    # Source repo was never touched
    assert _tree_hashes(repo) == before
