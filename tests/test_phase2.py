"""
Phase 2 gate tests: Discovery, JaCoCo, PIT, Descartes, Surefire, and Report tools (13.5 #1-#5).

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import asyncio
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

from test_gap_mcp import server  # noqa: E402
from test_gap_mcp.context import GapContext, Settings  # noqa: E402
from test_gap_mcp.discover import discover_reports  # noqa: E402
from test_gap_mcp.jacoco import format_jvm_descriptor, parse_jacoco_xml  # noqa: E402
from test_gap_mcp.pit import format_pit_test_name, parse_descartes_json, parse_pit_xml  # noqa: E402
from test_gap_mcp.project import inspect_project  # noqa: E402
from test_gap_mcp.safety import SafetyError  # noqa: E402
from test_gap_mcp.surefire import parse_surefire_files  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
REAL = FIXTURES / "real"
SAMPLE = FIXTURES / "projects" / "shop-pricing"


@pytest.fixture
def tools(tmp_path: Path):
    orig = server.ctx.settings
    server.ctx.settings = Settings(
        allowed_roots=(tmp_path.resolve(), FIXTURES.resolve()),
        work_dir=(tmp_path / "work").resolve(),
        report_dir=(tmp_path / "reports").resolve(),
    )
    server.ctx.source_indexes.clear()
    server.ctx.report_cache.clear()

    def run(name: str, **args) -> str:
        return asyncio.run(server.mcp._tool_manager.get_tool(name).fn(**args))

    try:
        yield run
    finally:
        server.ctx.settings = orig


# ------------------------------------------------------------------ 1. Discovery & Project

def test_project_stack_and_argline_warning(tmp_path: Path):
    ctx = GapContext(settings=Settings(allowed_roots=(SAMPLE.resolve(),), work_dir=(tmp_path / "work").resolve()))
    proj = inspect_project(SAMPLE, ctx)
    by_name = {m.name: m for m in proj.modules}
    assert set(by_name) == {"pricing", "billing"}

    assert by_name["pricing"].test_stack.primary_framework == "junit5"
    assert by_name["pricing"].test_stack.primary_assertion == "assertj"
    assert "mockito" in by_name["pricing"].test_stack.libraries
    assert by_name["pricing"].argline_warning == ""

    assert by_name["billing"].test_stack.primary_framework == "junit4"
    assert by_name["billing"].test_stack.primary_assertion == "hamcrest"
    assert "@{argLine}" in by_name["billing"].argline_warning


def test_discovery_newest_timestamped_aggregate_and_staleness(tmp_path: Path):
    repo = tmp_path / "shop-pricing"
    shutil.copytree(SAMPLE, repo)
    ctx = GapContext(settings=Settings(allowed_roots=(tmp_path.resolve(),), work_dir=(tmp_path / "work").resolve()))

    # Create timestamped PIT folders; newer folder must win
    p_old = repo / "pricing" / "target" / "pit-reports" / "202612081000" / "mutations.xml"
    p_new = repo / "pricing" / "target" / "pit-reports" / "202612081100" / "mutations.xml"
    p_old.parent.mkdir(parents=True, exist_ok=True)
    p_new.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REAL / "pricing-mutations-nomatrix.xml", p_old)
    shutil.copy2(REAL / "pricing-mutations-defaults-matrix.xml", p_new)
    os.utime(p_old, (1_700_000_000, 1_700_000_000))
    now = time.time()
    os.utime(p_new, (now - 10, now - 10))

    # Module JaCoCo + root aggregate JaCoCo: aggregate must NOT double-count when module report exists
    j_mod = repo / "pricing" / "target" / "site" / "jacoco" / "jacoco.xml"
    j_mod.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REAL / "pricing-jacoco.xml", j_mod)
    os.utime(j_mod, (now - 10, now - 10))

    j_agg = repo / "target" / "site" / "jacoco-aggregate" / "jacoco.xml"
    j_agg.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REAL / "pricing-jacoco.xml", j_agg)

    disc = discover_reports(repo, ctx)
    by_mod = {mr.module.name: mr for mr in disc.modules}
    assert by_mod["pricing"].pit is not None
    assert by_mod["pricing"].pit.path == p_new.resolve()
    assert by_mod["pricing"].jacoco is not None
    assert by_mod["pricing"].jacoco.path == j_mod.resolve()
    assert by_mod["pricing"].jacoco.is_aggregate is False
    # billing has no module report, and aggregate isn't double-used when pricing already has module report
    assert by_mod["billing"].jacoco is None
    assert any("Aggregate JaCoCo report skipped" in n for n in disc.notes)

    # Touch a source file newer than jacoco.xml -> staleness detected
    calc = repo / "pricing" / "src" / "main" / "java" / "com" / "acme" / "pricing" / "PriceCalculator.java"
    os.utime(calc, (now + 120, now + 120))
    disc2 = discover_reports(repo, ctx)
    pricing_jac = {mr.module.name: mr for mr in disc2.modules}["pricing"].jacoco
    assert pricing_jac is not None and pricing_jac.staleness.stale is True
    assert pricing_jac.staleness.newest_file == "PriceCalculator.java"


# ------------------------------------------------------------------ 2. JaCoCo

def test_jacoco_real_report_ranges_crap_descriptors_and_entity_guard(tmp_path: Path):
    rep = parse_jacoco_xml(REAL / "pricing-jacoco.xml")
    assert "com/acme/pricing" not in rep.packages
    assert "com.acme.pricing" in rep.packages

    by_key = {(m.class_fqcn, m.name): m for m in rep.methods}
    apply_disc = by_key[("com.acme.pricing.PriceCalculator", "applyDiscount")]
    assert apply_disc.lines.covered == 7
    assert apply_disc.lines.missed == 0
    assert apply_disc.line_pct == 100.0
    assert apply_disc.first_line == 9
    assert apply_disc.end_line == 17
    assert apply_disc.crap_score == pytest.approx(6.0, abs=0.01)

    tax_rate = by_key[("com.acme.pricing.TaxTable", "rateFor")]
    assert tax_rate.lines.covered == 0
    assert tax_rate.lines.missed > 10
    assert tax_rate.crap_score > 30.0

    params_str, ret_str = format_jvm_descriptor(apply_disc.desc)
    assert params_str == "(BigDecimal, Customer)"
    assert ret_str == "BigDecimal"

    # Inner class & lambda roll-up metadata check
    syn = tmp_path / "jacoco-lambda.xml"
    syn.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE report PUBLIC "-//JACOCO//DTD Report 1.1//EN" "report.dtd">'
        '<report name="demo"><package name="com/acme">'
        '<class name="com/acme/Outer$Inner" sourcefilename="Outer.java">'
        '<method name="lambda$run$0" desc="()V" line="12">'
        '<counter type="LINE" missed="0" covered="2"/><counter type="COMPLEXITY" missed="0" covered="1"/>'
        '</method></class>'
        '<sourcefile name="Outer.java"><line nr="12" mi="0" ci="3" mb="0" cb="0"/><line nr="13" mi="0" ci="2" mb="0" cb="0"/></sourcefile>'
        '</package></report>',
        encoding="utf-8",
    )
    syn_rep = parse_jacoco_xml(syn)
    lm = syn_rep.methods[0]
    assert lm.is_lambda is True
    assert lm.is_inner_class is True
    assert lm.enclosing_class == "com.acme.Outer"
    assert lm.enclosing_method == "run"
    assert lm.end_line == 13

    # Crafted <!ENTITY must be rejected
    evil = tmp_path / "evil.xml"
    evil.write_text(
        '<?xml version="1.0"?><!DOCTYPE report [<!ENTITY xxe "boom">]><report name="x"/>',
        encoding="utf-8",
    )
    with pytest.raises(SafetyError, match="ENTITY"):
        parse_jacoco_xml(evil)


# ------------------------------------------------------------------ 3 & 4. PIT & Descartes

def test_pit_real_reports_match_console_summary_and_matrix():
    rep_def = parse_pit_xml(REAL / "pricing-mutations-defaults-matrix.xml")
    assert rep_def.has_full_matrix is True
    assert rep_def.totals.total == 44
    assert rep_def.totals.killed == 12
    assert rep_def.totals.no_coverage == 21
    assert round(rep_def.totals.mutation_score_pct) == 27
    assert round(rep_def.totals.test_strength_pct) == 52

    calc_muts = rep_def.by_method[
        ("com.acme.pricing.PriceCalculator", "applyDiscount", "(Ljava/math/BigDecimal;Lcom/acme/pricing/Customer;)Ljava/math/BigDecimal;")
    ]
    assert len(calc_muts) == 5
    assert all(m.status == "SURVIVED" for m in calc_muts)
    succ = [format_pit_test_name(t) for t in calc_muts[0].succeeding_tests]
    assert "PriceCalculatorTest.calculatesPrice" in succ

    rep_str = parse_pit_xml(REAL / "pricing-mutations-stronger-matrix.xml")
    assert rep_str.totals.total == 68
    assert rep_str.totals.killed == 19
    assert rep_str.totals.no_coverage == 33
    assert round(rep_str.totals.mutation_score_pct) == 28
    assert round(rep_str.totals.test_strength_pct) == 54

    rep_nm = parse_pit_xml(REAL / "pricing-mutations-nomatrix.xml")
    assert rep_nm.has_full_matrix is False
    assert rep_nm.totals.total == 44


def test_descartes_real_report():
    drep = parse_descartes_json(REAL / "pricing-descartes-methods.json")
    pt_names = {(m.class_fqcn, m.name) for m in drep.pseudo_tested}
    assert ("com.acme.pricing.AuditService", "record") in pt_names
    assert ("com.acme.pricing.PriceCalculator", "applyDiscount") in pt_names
    coupon = drep.by_key[("com.acme.pricing.Coupon", "isValid", "(Ljava/lang/String;Ljava/math/BigDecimal;)Z")]
    assert coupon.classification == "tested"


# ------------------------------------------------------------------ 5. Surefire & Report tools

def test_surefire_real_reports_and_failing_suite():
    sf_dir = REAL / "surefire"
    green = parse_surefire_files(sorted(sf_dir.glob("pricing-*.xml")))
    assert green.total == 13
    assert green.skipped == 1
    assert green.is_green is True
    assert green.skipped_cases[0].name == "disabledTaxCheck"

    with_fail = parse_surefire_files(sorted(sf_dir.glob("*.xml")))
    assert with_fail.is_green is False
    assert with_fail.failures == 1
    assert "org.opentest4j.AssertionFailedError" in with_fail.failing_by_type


def test_report_tools_end_to_end(tools):
    cov_out = tools("testgap_read_coverage", path=str(REAL / "pricing-jacoco.xml"))
    assert "Worst methods by CRAP score" in cov_out
    assert "TaxTable.rateFor" in cov_out

    mut_nm = tools("testgap_read_mutations", path=str(REAL / "pricing-mutations-nomatrix.xml"))
    assert "no kill matrix" in mut_nm
    assert "Status legend:" in mut_nm

    mut_desc = tools("testgap_read_mutations", path=str(REAL / "pricing-descartes-methods.json"))
    assert "PSEUDO-TESTED" in mut_desc
    assert "AuditService.record" in mut_desc

    sf_out = tools("testgap_read_tests", path=str(REAL / "surefire"))
    assert "NOT green" in sf_out
    assert "AssertionFailedError" in sf_out
    assert "Slowest tests" in sf_out
