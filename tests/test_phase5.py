"""
Phase 5 gate tests: Test Suggestions (13.5 #9), Diff Mode (13.5 #10),
and Suggest -> Verify Integration Loop (13.5 #16).

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import asyncio
import hashlib
import os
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

FIXTURES = Path(__file__).resolve().parent / "fixtures"
REAL = FIXTURES / "real"
SAMPLE = FIXTURES / "projects" / "shop-pricing"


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

    now = time.time()
    os.utime(j_dst, (now, now))
    os.utime(p_dst, (now, now))
    return repo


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
        server.ctx.source_indexes.clear()

        def run(name: str, **args) -> str:
            return asyncio.run(server.mcp._tool_manager.get_tool(name).fn(**args))

        return run

    try:
        yield make_runner
    finally:
        server.ctx.settings = orig_settings
        server.ctx._job_manager = orig_jm
        server.ctx.last_analysis = orig_last


# ------------------------------------------------------------------ 9. Suggestions

def test_suggest_tests_styles_boundaries_verify_arrange_and_no_guessed_expected(sample_with_real_reports: Path, tools):
    run = tools(allow_build=False)
    calc_test_file = (
        sample_with_real_reports
        / "pricing" / "src" / "test" / "java" / "com" / "acme" / "pricing" / "PriceCalculatorTest.java"
    )
    before_bytes = calc_test_file.read_bytes()

    # JUnit 5 + AssertJ + BigDecimal + boundary 100 + quoted arrange + no guessed expected
    out_calc = run(
        "testgap_suggest_tests",
        repo_path=str(sample_with_real_reports),
        class_name="com.acme.pricing.PriceCalculator",
        method="applyDiscount",
    )
    assert "JUNIT5 + assertj" in out_calc
    assert "void applyDiscount" in out_calc
    assert "public void applyDiscount" not in out_calc
    assert "isEqualByComparingTo" in out_calc
    assert "99.99" in out_calc and "100.00" in out_calc and "100.01" in out_calc
    assert "PriceCalculatorTest.java:" in out_calc
    assert "PriceCalculator calculator = new PriceCalculator();" in out_calc
    assert "/* FILL IN:" in out_calc  # expected values never guessed
    assert "testgap_run_mutations(" in out_calc
    assert calc_test_file.read_bytes() == before_bytes  # never writes test files

    # Mockito verify(...) for void side effect on AuditService.record
    out_audit = run(
        "testgap_suggest_tests",
        repo_path=str(sample_with_real_reports),
        class_name="com.acme.pricing.AuditService",
        method="record",
    )
    assert "verify(auditLog).write(" in out_audit
    assert "AuditServiceTest.java:" in out_audit

    # JUnit 4 + Hamcrest style on billing module
    out_bill = run(
        "testgap_suggest_tests",
        repo_path=str(sample_with_real_reports),
        class_name="com.acme.billing.InvoiceFormatter",
    )
    assert "JUNIT4 + hamcrest" in out_bill
    assert "public void " in out_bill
    assert "assertThat(" in out_bill and ", is(" in out_bill


# ------------------------------------------------------------------ 10. Diff Mode

def test_diff_mode_on_git_repo_scopes_to_changed_lines(tmp_path: Path, tools):
    repo = make_git_repo(tmp_path, copy_real_reports=True)
    run = tools(allow_build=False)

    out = run("testgap_diff", repo_path=str(repo), base_ref="main", head_ref="HEAD")
    assert "merge-base" in out
    assert "changed lines covered:" in out
    assert "mutants on changed lines:" in out
    assert "ShippingRules.cost" in out
    assert "TaxTable.rateFor" in out
    # Unchanged classes must NOT appear in Methods to fix before merge
    assert "PriceCalculator.applyDiscount" not in out
    assert "AuditService.record" not in out


# ------------------------------------------------------------------ 16. Suggest -> Verify Loop

@pytest.mark.skipif(os.environ.get("TESTGAP_IT_MAVEN") != "1", reason="Set TESTGAP_IT_MAVEN=1 to run live Maven integration tests")
def test_integration_suggest_then_verify_kills_targeted_mutants(tmp_path: Path, tools, monkeypatch):
    jdk25 = Path(r"C:\Program Files\Java\jdk-25")
    if jdk25.is_dir():
        monkeypatch.setenv("JAVA_HOME", str(jdk25))

    run_on = tools(allow_build=True)

    # Copy 1: baseline PriceCalculator has 0% test strength (0/5 killed)
    repo1 = tmp_path / "copy1"
    shutil.copytree(SAMPLE, repo1)
    m1 = run_on(
        "testgap_run_mutations",
        repo_path=str(repo1),
        target_classes="com.acme.pricing.PriceCalculator",
        target_tests="com.acme.pricing.PriceCalculatorTest",
        module="pricing",
    )
    jid1 = m1.split("`", 2)[1]
    rec1 = server.ctx.job_manager.wait_for_job(jid1, timeout=240)
    assert rec1 is not None and rec1.status == "succeeded", rec1.error if rec1 else "missing"
    scores1 = rec1.result["class_scores"][0]
    assert scores1["detected"] == 0
    assert scores1["survived"] >= 5

    # Copy 2: test harness (not the server!) adds strong tests addressing the suggested boundaries/branches/rounding
    repo2 = tmp_path / "copy2"
    shutil.copytree(SAMPLE, repo2)
    test_file = repo2 / "pricing" / "src" / "test" / "java" / "com" / "acme" / "pricing" / "PriceCalculatorTest.java"
    test_file.write_text(
        """package com.acme.pricing;

import org.junit.jupiter.api.Test;

import java.math.BigDecimal;

import static org.assertj.core.api.Assertions.assertThat;

class PriceCalculatorTest {

    private final PriceCalculator calculator = new PriceCalculator();

    @Test
    void noDiscountBelowOneHundredForNonVip() {
        assertThat(calculator.applyDiscount(new BigDecimal("99.99"), new Customer("c1", false)))
                .isEqualByComparingTo("99.99");
    }

    @Test
    void tenPercentDiscountAtExactlyOneHundredForNonVip() {
        assertThat(calculator.applyDiscount(new BigDecimal("100.00"), new Customer("c2", false)))
                .isEqualByComparingTo("90.00");
        assertThat(calculator.applyDiscount(new BigDecimal("100.00"), null))
                .isEqualByComparingTo("90.00");
    }

    @Test
    void vipGetsExtraFivePercentAndHalfUpRounding() {
        assertThat(calculator.applyDiscount(new BigDecimal("100.05"), new Customer("vip", true)))
                .isEqualByComparingTo("85.04");
        assertThat(calculator.applyDiscount(new BigDecimal("10.05"), new Customer("vip", true)))
                .isEqualByComparingTo("9.55");
    }
}
""",
        encoding="utf-8",
    )

    m2 = run_on(
        "testgap_run_mutations",
        repo_path=str(repo2),
        target_classes="com.acme.pricing.PriceCalculator",
        target_tests="com.acme.pricing.PriceCalculatorTest",
        module="pricing",
    )
    jid2 = m2.split("`", 2)[1]
    rec2 = server.ctx.job_manager.wait_for_job(jid2, timeout=240)
    assert rec2 is not None and rec2.status == "succeeded", rec2.error if rec2 else "missing"
    scores2 = rec2.result["class_scores"][0]
    assert scores2["survived"] == 0, f"Expected 0 survived after adding suggested tests, got {scores2}"
    assert scores2["test_strength_pct"] == 100.0
