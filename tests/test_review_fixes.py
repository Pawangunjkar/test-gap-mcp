"""
Regression tests for the fixes made in the Claude Code review of the Antigravity build.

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
from test_gap_mcp.mutators import describe_mutant  # noqa: E402
from test_gap_mcp.pit import load_pit_merged, parse_pit_xml  # noqa: E402
from test_gap_mcp.runners import resolve_maven_java_home  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
REAL = FIXTURES / "real"
SAMPLE = FIXTURES / "projects" / "shop-pricing"
FULL_PIT = REAL / "pricing-mutations-defaults-matrix.xml"


def _partial_report(dst: Path, keep_class: str) -> Path:
    """The real report cut down to one class, as a targetClasses run for that class writes it."""
    tree = ET.parse(FULL_PIT)
    root = tree.getroot()
    for m in list(root.findall("mutation")):
        if m.findtext("mutatedClass") != keep_class:
            root.remove(m)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tree.write(dst, encoding="utf-8", xml_declaration=True)
    return dst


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


def test_two_conditions_on_one_line_are_described_separately():
    report = parse_pit_xml(FULL_PIT)
    src = (SAMPLE / "pricing/src/main/java/com/acme/pricing/PriceCalculator.java").read_text(encoding="utf-8")
    line13 = src.splitlines()[12]
    muts = sorted(
        (m for m in report.mutants if m.mutated_method == "applyDiscount" and m.line_number == 13),
        key=lambda m: m.ordinal,
    )
    assert len(muts) == 2
    texts = [describe_mutant(m.mutator, m.description, line13, m.ordinal, m.siblings)[0] for m in muts]
    assert "`customer != null`" in texts[0]
    assert "`customer.vip()`" in texts[1]
    assert texts[0] != texts[1]


def test_partial_mutation_run_does_not_hide_other_classes(tmp_path: Path):
    older = tmp_path / "old" / "mutations.xml"
    shutil.copy2(FULL_PIT, older.parent.mkdir(parents=True) or older)
    newest = _partial_report(tmp_path / "new" / "mutations.xml", "com.acme.pricing.PriceCalculator")
    merged = load_pit_merged(newest, [older])
    classes = {m.mutated_class for m in merged.mutants}
    assert "com.acme.pricing.AuditService" in classes
    assert merged.merged_from == [older]
    # The class the newest run covered comes only from the newest run (no double counting).
    pc = [m for m in merged.mutants if m.mutated_class == "com.acme.pricing.PriceCalculator"]
    assert len(pc) == len([m for m in parse_pit_xml(newest).mutants])


def test_find_gaps_keeps_audit_service_after_a_one_class_rerun(tools, tmp_path: Path):
    repo = tmp_path / "shop-pricing"
    shutil.copytree(SAMPLE, repo)
    jac = repo / "pricing/target/site/jacoco/jacoco.xml"
    jac.parent.mkdir(parents=True)
    shutil.copy2(REAL / "pricing-jacoco.xml", jac)
    old_pit = repo / "pricing/target/pit-reports/mutations.xml"
    old_pit.parent.mkdir(parents=True)
    shutil.copy2(FULL_PIT, old_pit)
    new_pit = _partial_report(repo / "pricing/target/pit-reports/20991231/mutations.xml", "com.acme.pricing.PriceCalculator")
    now = time.time()
    os.utime(jac, (now, now))
    os.utime(old_pit, (now, now))
    os.utime(new_pit, (now + 60, now + 60))

    out = tools("testgap_find_gaps", repo_path=str(repo))
    assert "AuditService.record" in out
    assert "PriceCalculator.applyDiscount" in out


def test_maven_jdk_prefers_explicit_setting(monkeypatch, tmp_path: Path):
    ctx = GapContext(settings=Settings(allowed_roots=(tmp_path,), java_home=str(tmp_path / "jdk-21")))
    home, note = resolve_maven_java_home(ctx)
    assert home == str(tmp_path / "jdk-21")
    assert "TESTGAP_JAVA_HOME" in note


@pytest.mark.skipif(shutil.which("java") is None, reason="no java on PATH")
def test_maven_jdk_uses_path_java_when_java_home_is_unusable(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("JAVA_HOME", str(tmp_path / "no-such-jdk"))
    ctx = GapContext(settings=Settings(allowed_roots=(tmp_path,)))
    home, note = resolve_maven_java_home(ctx)
    assert home and Path(home).is_dir()
    assert "the java on PATH" in note
