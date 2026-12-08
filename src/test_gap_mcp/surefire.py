"""
Maven Surefire / Failsafe and Gradle `TEST-*.xml` report reader.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from test_gap_mcp.safety import parse_xml_safe


@dataclass(frozen=True)
class TestCaseRecord:
    classname: str
    name: str
    time_sec: float
    status: str  # "passed" | "failure" | "error" | "skipped" | "flaky"
    failure_type: str = ""
    message: str = ""
    detail: str = ""


@dataclass
class SurefireSummary:
    files_read: int = 0
    total: int = 0
    failures: int = 0
    errors: int = 0
    skipped: int = 0
    flaky: int = 0
    time_sec: float = 0.0
    cases: list[TestCaseRecord] = field(default_factory=list)

    @property
    def passed(self) -> int:
        return max(0, self.total - self.failures - self.errors - self.skipped)

    @property
    def is_green(self) -> bool:
        return self.failures == 0 and self.errors == 0

    @property
    def slowest_10(self) -> list[TestCaseRecord]:
        return sorted(self.cases, key=lambda c: c.time_sec, reverse=True)[:10]

    @property
    def failing_by_type(self) -> dict[str, list[TestCaseRecord]]:
        grouped: dict[str, list[TestCaseRecord]] = {}
        for c in self.cases:
            if c.status in ("failure", "error"):
                key = c.failure_type or c.status
                grouped.setdefault(key, []).append(c)
        return grouped

    @property
    def skipped_cases(self) -> list[TestCaseRecord]:
        return [c for c in self.cases if c.status == "skipped"]

    @property
    def flaky_cases(self) -> list[TestCaseRecord]:
        return [c for c in self.cases if c.status == "flaky"]


def _parse_suite_el(suite: ET.Element, summary: SurefireSummary) -> None:
    s_tests = int(float(suite.attrib.get("tests") or 0))
    s_fail = int(float(suite.attrib.get("failures") or 0))
    s_err = int(float(suite.attrib.get("errors") or 0))
    s_skip = int(float(suite.attrib.get("skipped") or 0))
    s_time = float(suite.attrib.get("time") or 0.0)

    summary.total += s_tests
    summary.failures += s_fail
    summary.errors += s_err
    summary.skipped += s_skip
    summary.time_sec += s_time

    for tc in suite.findall("testcase"):
        cls = (tc.attrib.get("classname") or suite.attrib.get("name") or "").strip()
        name = (tc.attrib.get("name") or "").strip()
        t_sec = float(tc.attrib.get("time") or 0.0)

        fail_el = tc.find("failure")
        err_el = tc.find("error")
        skip_el = tc.find("skipped")
        flaky_el = (
            tc.find("flakyFailure")
            if tc.find("flakyFailure") is not None
            else (
                tc.find("rerunFailure")
                if tc.find("rerunFailure") is not None
                else (tc.find("flakyError") if tc.find("flakyError") is not None else tc.find("rerunError"))
            )
        )

        if fail_el is not None:
            summary.cases.append(
                TestCaseRecord(
                    classname=cls,
                    name=name,
                    time_sec=t_sec,
                    status="failure",
                    failure_type=(fail_el.attrib.get("type") or "AssertionError").strip(),
                    message=(fail_el.attrib.get("message") or "").strip(),
                    detail=(fail_el.text or "").strip(),
                )
            )
        elif err_el is not None:
            summary.cases.append(
                TestCaseRecord(
                    classname=cls,
                    name=name,
                    time_sec=t_sec,
                    status="error",
                    failure_type=(err_el.attrib.get("type") or "Error").strip(),
                    message=(err_el.attrib.get("message") or "").strip(),
                    detail=(err_el.text or "").strip(),
                )
            )
        elif skip_el is not None:
            summary.cases.append(
                TestCaseRecord(
                    classname=cls,
                    name=name,
                    time_sec=t_sec,
                    status="skipped",
                    message=(skip_el.attrib.get("message") or skip_el.text or "").strip(),
                )
            )
        elif flaky_el is not None:
            summary.flaky += 1
            summary.cases.append(
                TestCaseRecord(
                    classname=cls,
                    name=name,
                    time_sec=t_sec,
                    status="flaky",
                    failure_type=(flaky_el.attrib.get("type") or "Flaky").strip(),
                    message=(flaky_el.attrib.get("message") or "").strip(),
                )
            )
        else:
            summary.cases.append(
                TestCaseRecord(
                    classname=cls,
                    name=name,
                    time_sec=t_sec,
                    status="passed",
                )
            )


def parse_surefire_files(paths: list[Path]) -> SurefireSummary:
    """Parse one or more Surefire/Failsafe `TEST-*.xml` files into a single summary."""
    summary = SurefireSummary()
    for p in paths:
        if not p.is_file():
            continue
        root = parse_xml_safe(p, allow_entity_free_doctype=False)
        summary.files_read += 1
        if root.tag == "testsuite":
            _parse_suite_el(root, summary)
        elif root.tag == "testsuites":
            for suite in root.findall("testsuite"):
                _parse_suite_el(suite, summary)
    return summary
