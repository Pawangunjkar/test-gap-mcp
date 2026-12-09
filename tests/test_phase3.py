"""
Phase 3 gate tests: Gaps & Ranking (13.5 #6), Static Test Scan & Assertion Styles (13.5 #7),
Mutator Catalogue Meta-Test (13.5 #8), and Gap Tools.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from test_gap_mcp import server  # noqa: E402
from test_gap_mcp.context import GapContext, Settings  # noqa: E402
from test_gap_mcp.gaps import analyze_gaps  # noqa: E402
from test_gap_mcp.mutators import describe_mutant, lookup_mutator, render_mutators_markdown  # noqa: E402
from test_gap_mcp.pit import parse_descartes_json  # noqa: E402
from test_gap_mcp.testscan import scan_test_file  # noqa: E402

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
    orig = server.ctx.settings
    orig_last = server.ctx.last_analysis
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
        server.ctx.last_analysis = orig_last


# ------------------------------------------------------------------ 6. Gaps & Ranking

def test_gaps_classification_ranking_trivial_exclusion_and_min_mutants(sample_with_real_reports: Path, tmp_path: Path):
    ctx = GapContext(
        settings=Settings(
            allowed_roots=(tmp_path.resolve(),),
            work_dir=(tmp_path / "work").resolve(),
            min_mutants=2,
            exclude_trivial=True,
        )
    )
    analysis = analyze_gaps(sample_with_real_reports, ctx)
    by_method = {(g.class_fqcn, g.method_name): g for g in analysis.gaps}

    assert by_method[("com.acme.pricing.PriceCalculator", "applyDiscount")].kind == "G1"
    assert by_method[("com.acme.pricing.AuditService", "record")].kind == "G1"
    assert by_method[("com.acme.pricing.ShippingRules", "cost")].kind == "G2"
    assert by_method[("com.acme.pricing.TaxTable", "rateFor")].kind == "G3"

    # Control and trivial methods must NOT appear in ranked gaps
    assert ("com.acme.pricing.Coupon", "isValid") not in by_method
    assert ("com.acme.pricing.Order", "getId") not in by_method
    assert ("com.acme.pricing.Order", "equals") not in by_method
    assert ("com.acme.pricing.Order", "hashCode") not in by_method
    assert ("com.acme.pricing.Order", "toString") not in by_method
    assert analysis.trivial_excluded >= 5
    assert "Coupon.isValid" in analysis.fully_checked

    # Ranking order: G1 applyDiscount and G1 record rank at the top
    ranked_names = [(g.class_fqcn.rsplit(".", 1)[-1], g.method_name, g.kind) for g in analysis.gaps]
    assert ranked_names[0] == ("PriceCalculator", "applyDiscount", "G1")
    assert ranked_names[1] == ("AuditService", "record", "G1")

    # TESTGAP_MIN_MUTANTS=3 prevents AuditService.record (only 2 mutants) from being labelled G1
    ctx_strict = GapContext(
        settings=Settings(
            allowed_roots=(tmp_path.resolve(),),
            work_dir=(tmp_path / "work").resolve(),
            min_mutants=3,
        )
    )
    analysis_strict = analyze_gaps(sample_with_real_reports, ctx_strict)
    strict_map = {(g.class_fqcn, g.method_name): g for g in analysis_strict.gaps}
    assert strict_map[("com.acme.pricing.PriceCalculator", "applyDiscount")].kind == "G1"
    assert ("com.acme.pricing.AuditService", "record") not in strict_map


def test_find_gaps_uncovered_method_and_staleness_tools(sample_with_real_reports: Path, tools):
    out = tools("testgap_find_gaps", repo_path=str(sample_with_real_reports))
    assert "PriceCalculator.applyDiscount" in out
    assert "AuditService.record" in out
    assert "ShippingRules.cost" in out
    assert "TaxTable.rateFor" in out
    assert "Coupon.isValid fully checked" in out
    assert "trivial method" in out
    assert "Test smells" in out
    assert "PriceCalculatorTest.calculatesPrice" in out

    unc = tools("testgap_uncovered", repo_path=str(sample_with_real_reports))
    assert "TaxTable.rateFor" in unc

    deep = tools(
        "testgap_method",
        repo_path=str(sample_with_real_reports),
        class_name="com.acme.pricing.PriceCalculator",
        method="applyDiscount",
    )
    assert "G1 — covered but not checked" in deep
    assert "✔" in deep
    assert "SURVIVED" in deep
    assert "PriceCalculatorTest.calculatesPrice" in deep

    # Staleness warning appears when source is newer than report
    calc = sample_with_real_reports / "pricing" / "src" / "main" / "java" / "com" / "acme" / "pricing" / "PriceCalculator.java"
    future = time.time() + 120
    os.utime(calc, (future, future))
    stale_out = tools("testgap_find_gaps", repo_path=str(sample_with_real_reports))
    assert "stale" in stale_out.lower()


# ------------------------------------------------------------------ 7. Static Test Scan

def test_static_scan_finds_sample_smells_without_false_positives(sample_with_real_reports: Path, tools):
    out = tools("testgap_scan_tests", repo_path=str(sample_with_real_reports))
    assert "PriceCalculatorTest.calculatesPrice" in out
    assert "ShippingRulesTest.handlesError" in out
    assert "TestSmellsSampleTest.testWithNoAssertion" in out
    assert "TestSmellsSampleTest.testAlwaysTrue" in out
    assert "TestSmellsSampleTest.disabledTaxCheck" in out

    # Valid recognised styles in TestSmellsSampleTest must NOT be flagged
    assert "validJunitAssertionsAndThrows" not in out
    assert "validMockitoVerify" not in out
    assert "validHelperAssertion" not in out
    # CouponTest and InvoiceFormatterTest must have zero smells
    assert "CouponTest" not in out
    assert "InvoiceFormatterTest" not in out


@pytest.mark.parametrize(
    "style_name,test_code",
    [
        ("junit_assertEquals", "@Test void t() { assertEquals(2, 1 + 1); }"),
        ("junit_assertThrows", "@Test void t() { assertThrows(IllegalArgumentException.class, () -> fn()); }"),
        ("junit_assertAll", "@Test void t() { assertAll(() -> assertTrue(ok())); }"),
        ("assertj_assertThat", "@Test void t() { assertThat(res).isEqualTo(10); }"),
        ("assertj_thrownBy", "@Test void t() { assertThatThrownBy(() -> fn()).isInstanceOf(RuntimeException.class); }"),
        ("assertj_softly", "@Test void t() { softly.assertThat(res).isPositive(); }"),
        ("hamcrest_assertThat", "@Test public void t() { assertThat(res, is(10)); }"),
        ("truth_assertThat", "@Test void t() { assertWithMessage(\"ok\").that(res).isEqualTo(10); }"),
        ("mockito_verify", "@Test void t() { svc.run(); verify(dep).save(); }"),
        ("mockito_bdd_then", "@Test void t() { svc.run(); then(dep).should().save(); }"),
        ("mockito_inOrder", "@Test void t() { InOrder ord = inOrder(a, b); ord.verify(a).step(); }"),
        ("spring_mockmvc", "@Test void t() throws Exception { mockMvc.perform(get(\"/x\")).andExpect(status().isOk()); }"),
        ("spring_webtestclient", "@Test void t() { webClient.get().uri(\"/x\").exchange().expectStatus().isOk(); }"),
        ("restassured_then", "@Test void t() { given().when().get(\"/x\").then().statusCode(200); }"),
        ("reactor_stepverifier", "@Test void t() { StepVerifier.create(flux).expectNext(1).verifyComplete(); }"),
        ("awaitility_untilAsserted", "@Test void t() { await().untilAsserted(() -> assertEquals(1, count())); }"),
        ("junit4_expected_attr", "@Test(expected = IllegalStateException.class) public void t() { svc.boom(); }"),
        ("junit4_expected_rule", "@Test public void t() { thrown.expect(IllegalStateException.class); svc.boom(); }"),
        (
            "local_helper_check",
            "@Test void t() { checkTotal(calc.apply(10)); }\nprivate void checkTotal(int v) { assertEquals(10, v); }",
        ),
    ],
)
def test_recognized_assertion_styles_never_flagged_as_no_assertion(tmp_path: Path, style_name: str, test_code: str):
    tf = tmp_path / f"{style_name}Test.java"
    tf.write_text(f"package com.acme;\nclass {style_name}Test {{\n{test_code}\n}}\n", encoding="utf-8")
    scans = scan_test_file(tf)
    assert len(scans) == 1
    smell_kinds = {kind for kind, _, _ in scans[0].smells}
    assert "no_assertion" not in smell_kinds, f"False no_assertion for style {style_name}: {scans[0].smells}"


# ------------------------------------------------------------------ 8. Mutator Catalogue Meta-Test

def test_every_real_mutator_in_catalogue_and_resource_exposed():
    real_mutators: set[str] = set()
    for fname in (
        "pricing-mutations-defaults-matrix.xml",
        "pricing-mutations-stronger-matrix.xml",
        "pricing-mutations-nomatrix.xml",
        "pricing-descartes-mutations.xml",
    ):
        root = ET.parse(REAL / fname).getroot()
        for m in root.findall("mutation"):
            mut = (m.findtext("mutator") or "").strip()
            if mut:
                real_mutators.add(mut)

    drep = parse_descartes_json(REAL / "pricing-descartes-methods.json")
    for op in drep.mutators:
        real_mutators.add(op)

    missing = [m for m in sorted(real_mutators) if lookup_mutator(m) is None]
    assert not missing, f"Mutators in real reports missing from catalogue: {missing}"

    meaning, idea = describe_mutant(
        "org.pitest.mutationtest.engine.gregor.mutators.ConditionalsBoundaryMutator",
        "changed conditional boundary",
        'if (total.compareTo(new BigDecimal("100")) >= 0) {',
    )
    assert "boundary" in meaning.lower()
    assert ">=" in meaning

    md = render_mutators_markdown()
    assert "CONDITIONALS_BOUNDARY" in md
    assert "EXPERIMENTAL_SWITCH" in md
    assert "DESCARTES_VOID" in md

    res_txt = asyncio.run(server.mcp.read_resource("testgap://mutators"))
    combined = "\n".join(getattr(c, "content", getattr(c, "text", str(c))) for c in res_txt)
    assert "CONDITIONALS_BOUNDARY" in combined
