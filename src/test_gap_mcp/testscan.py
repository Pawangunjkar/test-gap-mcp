"""
Static test-source scanner: assertion recognition (JUnit, AssertJ, Hamcrest,
Truth, Mockito, MockMvc/WebTestClient, RestAssured, StepVerifier, Awaitility,
ExpectedException, local assert*/verify*/check*/expect* helpers), smell detection
(G4), and production method call tracking.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from test_gap_mcp.project import ModuleInfo, ProjectStructure
from test_gap_mcp.source_map import SourceIndex, strip_comments_and_strings

_TEST_ANNOT_RE = re.compile(r"@(?:Test|ParameterizedTest|RepeatedTest|TestFactory)\b")
_DISABLED_RE = re.compile(r"@(?:Disabled|Ignore)\s*(?:\(\s*\"([^\"]*)\"\s*\))?")
_EXPECTED_EXC_PARAM_RE = re.compile(r"@Test\s*\([^)]*\bexpected\s*=")
_METH_HEADER_RE = re.compile(
    r"^\s*(?:@[A-Za-z_][A-Za-z0-9_.]*(?:\s*\([^)]*\))?\s+)*"
    r"(?:(?:public|protected|private|static|final|synchronized)\s+)*"
    r"(?:void|[\w<>.\[\]]+)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^;{]*\)\s*(?:throws\s+[^{]+)?\{"
)
_HELPER_DECL_RE = re.compile(
    r"\b(?:private|protected|public|static)?\s*(?:void|[\w<>.\[\]]+)\s+"
    r"((?:assert|verify|check|expect)[A-Za-z0-9_]*)\s*\([^;{]*\)\s*(?:throws\s+[^{]+)?\{"
)

_ASSERT_CALL_RE = re.compile(
    r"\b(?:"
    r"assert(?:Equals|NotEquals|True|False|Null|NotNull|Same|NotSame|Throws|DoesNotThrow|"
    r"All|Timeout|TimeoutPreemptively|ArrayEquals|IterableEquals|LinesMatch|InstanceOf)|"
    r"fail|assertThat|assertThatThrownBy|assertThatCode|assertThatExceptionOfType|"
    r"assertThatNullPointerException|assertThatIllegalArgumentException|"
    r"assertThatIllegalStateException|assertWithMessage|"
    r"verify|verifyNoInteractions|verifyNoMoreInteractions|inOrder|"
    r"StepVerifier|untilAsserted"
    r")\s*\("
    r"|\.\s*(?:andExpect|expectStatus|expectBody|expectHeader|expectJsonPath|"
    r"should|verifyComplete|verifyError|verifyErrorMatches|until)\s*\("
    r"|\.\s*then\s*\(\s*\)"
    r"|\bthen\s*\([^)]+\)\s*\.\s*should\b"
    r"|\bsoftly\s*\.\s*assertThat\b"
    r"|\b\w+\s*\.\s*expect(?:Message)?\s*\("
)

_ASSERT_NOT_NULL_CALL_RE = re.compile(
    r"(?:assertNotNull\s*\([^)]+\)"
    r"|assertThat\s*\([^)]+\)\s*\.\s*isNotNull\s*\(\s*\)"
    r"|assertThat\s*\([^)]+\s*,\s*(?:CoreMatchers\.)?notNullValue\s*\(\s*\)\s*\)"
    r"|assertTrue\s*\([^)]*!=\s*null[^)]*\))"
)
_ALWAYS_TRUE_RE = re.compile(
    r"\b(?:assertTrue\s*\(\s*true\s*\)|assertFalse\s*\(\s*false\s*\)"
    r"|assertThat\s*\(\s*true\s*\)\s*\.\s*isTrue\s*\(\s*\))"
)
_SAME_EQ_RE = re.compile(
    r"\bassertEquals\s*\(\s*([A-Za-z0-9_.()]+)\s*,\s*\1\s*\)"
    r"|\bassertThat\s*\(\s*([A-Za-z0-9_.()]+)\s*\)\s*\.\s*isEqualTo\s*\(\s*\2\s*\)"
)
_THREAD_SLEEP_RE = re.compile(r"\bThread\s*\.\s*sleep\s*\(")
_CATCH_BLOCK_RE = re.compile(r"\bcatch\s*\([^)]+\)\s*\{([^{}]*)\}")
_LOG_ONLY_LINE_RE = re.compile(r"^(?:log(?:ger)?\.\w+|System\.(?:out|err)\.\w+|e\.printStackTrace)\b")
_FAIL_CALL_RE = re.compile(r"\bfail\s*\(")

_VAR_DECL_RE = re.compile(r"\b([A-Z][A-Za-z0-9_]*)\s+([a-z_][A-Za-z0-9_]*)\s*(?:=|[;),])")
_CALL_ON_VAR_RE = re.compile(r"\b([a-z_][A-Za-z0-9_]*)\s*\.\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_NEW_CALL_RE = re.compile(r"\bnew\s+([A-Z][A-Za-z0-9_]*)\s*\([^)]*\)\s*\.\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_PACKAGE_RE = re.compile(r"^\s*package\s+([A-Za-z0-9_.]+)\s*;?", re.MULTILINE)
_CLASS_NAME_RE = re.compile(r"\b(?:class|record|interface)\s+([A-Za-z_][A-Za-z0-9_]*)\b")
_IMPORT_FQCN_RE = re.compile(r"^\s*import\s+(?:static\s+)?([A-Za-z0-9_.]+)\s*;", re.MULTILINE)


@dataclass
class TestMethodScan:
    test_class_fqcn: str
    test_class_simple: str
    method_name: str
    file_path: Path
    start_line: int
    end_line: int
    assertion_count: int
    smells: list[tuple[str, str, int]] = field(default_factory=list)  # (kind, message, line)
    called_methods: list[tuple[str, str]] = field(default_factory=list)  # (prod_fqcn, method_name)
    disabled_reason: str = ""
    has_thread_sleep: bool = False

    @property
    def qualified_name(self) -> str:
        return f"{self.test_class_simple}.{self.method_name}"


@dataclass
class TestScanSummary:
    files_scanned: int = 0
    tests_found: int = 0
    methods: list[TestMethodScan] = field(default_factory=list)
    by_prod_method: dict[tuple[str, str], list[TestMethodScan]] = field(default_factory=dict)

    @property
    def smells(self) -> list[tuple[TestMethodScan, str, str, int]]:
        out: list[tuple[TestMethodScan, str, str, int]] = []
        for tm in self.methods:
            for kind, msg, ln in tm.smells:
                out.append((tm, kind, msg, ln))
        return out


def _brace_block_end(lines: list[str], start_idx: int) -> int:
    """Return 0-based index of the closing `}` matching the first `{` on `start_idx`."""
    depth = 0
    opened = False
    for i in range(start_idx, len(lines)):
        for ch in lines[i]:
            if ch == "{":
                depth += 1
                opened = True
            elif ch == "}":
                depth -= 1
                if opened and depth <= 0:
                    return i
    return len(lines) - 1


def _extract_assertion_helpers(stripped_lines: list[str]) -> set[str]:
    """Find helper methods in the same test class named assert*/verify*/check*/expect* that contain assertions."""
    helpers: set[str] = set()
    for i, ln in enumerate(stripped_lines):
        hm = _HELPER_DECL_RE.search(ln)
        if not hm:
            continue
        hname = hm.group(1)
        end_i = _brace_block_end(stripped_lines, i)
        body = "\n".join(stripped_lines[i : end_i + 1])
        if _ASSERT_CALL_RE.search(body):
            helpers.add(hname)
    return helpers


def _build_type_resolver(raw_text: str, pkg: str, index: Optional[SourceIndex]) -> dict[str, str]:
    """Map simple class name -> production FQCN using imports and same-package classes."""
    simple_to_fqcn: dict[str, str] = {}
    if index is not None:
        for fqcn in index.class_to_files:
            simple = fqcn.rsplit(".", 1)[-1]
            if pkg and fqcn == f"{pkg}.{simple}":
                simple_to_fqcn[simple] = fqcn
            elif simple not in simple_to_fqcn:
                simple_to_fqcn[simple] = fqcn
    for m in _IMPORT_FQCN_RE.finditer(raw_text):
        imp = m.group(1)
        if not imp.endswith(".*"):
            simple = imp.rsplit(".", 1)[-1]
            if index is None or imp in index.class_to_files:
                simple_to_fqcn[simple] = imp
    return simple_to_fqcn


def _detect_smells_in_body(
    body_stripped: str,
    start_line: int,
    *,
    has_expected_param: bool,
    has_expected_rule: bool,
    helpers: set[str],
    disabled_reason: Optional[str],
) -> tuple[int, list[tuple[str, str, int]], bool]:
    """Return `(assertion_count, smells, has_thread_sleep)` for one test method."""
    smells: list[tuple[str, str, int]] = []
    if disabled_reason is not None:
        reason_txt = f" ({disabled_reason})" if disabled_reason else ""
        smells.append(("disabled", f"disabled test{reason_txt}", start_line))
        return 0, smells, False

    direct_asserts = _ASSERT_CALL_RE.findall(body_stripped)
    helper_hits = 0
    if helpers:
        helper_pat = re.compile(r"\b(?:" + "|".join(re.escape(h) for h in sorted(helpers)) + r")\s*\(")
        # Skip the declaration line itself (if any); count calls inside body
        body_after_sig = body_stripped.split("{", 1)[-1]
        helper_hits = len(helper_pat.findall(body_after_sig))

    rule_hits = 1 if (has_expected_param or (has_expected_rule and ".expect" in body_stripped)) else 0
    total_asserts = len(direct_asserts) + helper_hits + rule_hits

    has_sleep = bool(_THREAD_SLEEP_RE.search(body_stripped))
    if has_sleep:
        smells.append(("sleep", "calls Thread.sleep(...) — slow/flaky", start_line))

    if _ALWAYS_TRUE_RE.search(body_stripped) or _SAME_EQ_RE.search(body_stripped):
        smells.append(("always_passes", "assertion always passes (e.g. assertTrue(true))", start_line))

    # Swallowed catch blocks: catch (...) { empty or logging only } without fail() in try
    for cm in _CATCH_BLOCK_RE.finditer(body_stripped):
        catch_body = cm.group(1).strip()
        catch_lines = [ln.strip().rstrip(";") for ln in catch_body.splitlines() if ln.strip()]
        only_logs = all(_LOG_ONLY_LINE_RE.match(cl) for cl in catch_lines)
        if not catch_lines or only_logs:
            # Estimate line number of catch
            prefix_lines = body_stripped[: cm.start()].count("\n")
            if not _FAIL_CALL_RE.search(body_stripped):
                smells.append(("swallowed_exception", f"empty/logging-only catch block (line {start_line + prefix_lines})", start_line + prefix_lines))

    if total_asserts == 0:
        smells.append(("no_assertion", "no assertions found in test body", start_line))
    else:
        not_null_calls = _ASSERT_NOT_NULL_CALL_RE.findall(body_stripped)
        if not_null_calls and len(not_null_calls) == total_asserts and helper_hits == 0 and rule_hits == 0:
            smells.append(("weak_only", "only asserts isNotNull() / assertNotNull()", start_line))

    return total_asserts, smells, has_sleep


def scan_test_file(path: Path, index: Optional[SourceIndex] = None) -> list[TestMethodScan]:
    """Scan a single `.java`/`.kt` test file for test methods, assertions, smells, and prod calls."""
    try:
        raw_text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    pkg_m = _PACKAGE_RE.search(raw_text)
    pkg = pkg_m.group(1) if pkg_m else ""
    cls_m = _CLASS_NAME_RE.search(raw_text)
    cls_simple = cls_m.group(1) if cls_m else path.stem
    cls_fqcn = f"{pkg}.{cls_simple}" if pkg else cls_simple

    stripped = strip_comments_and_strings(raw_text)
    stripped_lines = stripped.splitlines()
    raw_lines = raw_text.splitlines()
    helpers = _extract_assertion_helpers(stripped_lines)
    simple_to_fqcn = _build_type_resolver(raw_text, pkg, index)
    has_expected_rule = "ExpectedException" in raw_text

    # Collect class-level field variable types (e.g. `private final PriceCalculator calculator = ...`)
    class_var_types: dict[str, str] = {}
    for vm in _VAR_DECL_RE.finditer(stripped):
        tname, vname = vm.group(1), vm.group(2)
        if tname in simple_to_fqcn:
            class_var_types[vname] = simple_to_fqcn[tname]

    results: list[TestMethodScan] = []
    i = 0
    n = len(stripped_lines)
    while i < n:
        ln = stripped_lines[i]
        if _TEST_ANNOT_RE.search(ln):
            # Look back a couple lines and forward to method signature for @Disabled/@Ignore & @Test(expected=)
            annot_start = max(0, i - 3)
            sig_line_idx = -1
            for j in range(i, min(n, i + 8)):
                if _METH_HEADER_RE.search(stripped_lines[j]):
                    sig_line_idx = j
                    break
            if sig_line_idx == -1:
                i += 1
                continue

            annot_raw = "\n".join(raw_lines[annot_start : sig_line_idx + 1])
            dm = _DISABLED_RE.search(annot_raw)
            disabled_reason: Optional[str] = (dm.group(1) or "") if dm else None
            has_expected_param = bool(_EXPECTED_EXC_PARAM_RE.search(annot_raw))

            mm = _METH_HEADER_RE.search(stripped_lines[sig_line_idx])
            assert mm is not None
            meth_name = mm.group(1)
            end_idx = _brace_block_end(stripped_lines, sig_line_idx)
            body_stripped = "\n".join(stripped_lines[sig_line_idx : end_idx + 1])

            assert_cnt, smells, has_sleep = _detect_smells_in_body(
                body_stripped,
                sig_line_idx + 1,
                has_expected_param=has_expected_param,
                has_expected_rule=has_expected_rule,
                helpers=helpers,
                disabled_reason=disabled_reason,
            )

            # Local variable types override/supplement class fields
            var_types = dict(class_var_types)
            for vm in _VAR_DECL_RE.finditer(body_stripped):
                tname, vname = vm.group(1), vm.group(2)
                if tname in simple_to_fqcn:
                    var_types[vname] = simple_to_fqcn[tname]

            called: list[tuple[str, str]] = []
            for cm in _CALL_ON_VAR_RE.finditer(body_stripped):
                vname, mcalled = cm.group(1), cm.group(2)
                if vname in var_types:
                    pair = (var_types[vname], mcalled)
                    if pair not in called:
                        called.append(pair)
            for ncm in _NEW_CALL_RE.finditer(body_stripped):
                tname, mcalled = ncm.group(1), ncm.group(2)
                if tname in simple_to_fqcn:
                    pair = (simple_to_fqcn[tname], mcalled)
                    if pair not in called:
                        called.append(pair)

            results.append(
                TestMethodScan(
                    test_class_fqcn=cls_fqcn,
                    test_class_simple=cls_simple,
                    method_name=meth_name,
                    file_path=path,
                    start_line=sig_line_idx + 1,
                    end_line=end_idx + 1,
                    assertion_count=assert_cnt,
                    smells=smells,
                    called_methods=called,
                    disabled_reason=disabled_reason or "",
                    has_thread_sleep=has_sleep,
                )
            )
            i = end_idx + 1
            continue
        i += 1

    return results


def scan_repo_tests(
    project: ProjectStructure,
    index: Optional[SourceIndex] = None,
    *,
    module_filter: str = "",
) -> TestScanSummary:
    """Scan all test files in `project` (optionally filtered to one module)."""
    summary = TestScanSummary()
    mod_f = module_filter.strip().lower()

    for mod in project.modules:
        if mod_f and mod.name.lower() != mod_f and mod.rel_path.lower() != mod_f:
            continue
        for troot in mod.test_roots:
            if not troot.is_dir():
                continue
            for tf in sorted(troot.rglob("*")):
                if tf.suffix.lower() not in (".java", ".kt"):
                    continue
                summary.files_scanned += 1
                scans = scan_test_file(tf, index=index)
                for tm in scans:
                    summary.tests_found += 1
                    summary.methods.append(tm)
                    if not any(sk == "disabled" for sk, _, _ in tm.smells):
                        for pair in tm.called_methods:
                            summary.by_prod_method.setdefault(pair, []).append(tm)

    return summary
