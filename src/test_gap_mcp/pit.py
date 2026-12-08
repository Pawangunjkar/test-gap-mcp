"""
PIT `mutations.xml` and Descartes `methods.json` report readers.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from test_gap_mcp.jacoco import format_jvm_descriptor
from test_gap_mcp.safety import SafetyError, parse_xml_safe

# PIT DetectionStatus classification (org.pitest.mutationtest.DetectionStatus)
DETECTED_STATUSES = frozenset({"KILLED", "TIMED_OUT", "MEMORY_ERROR", "RUN_ERROR"})
COVERED_NOT_DETECTED_STATUSES = frozenset({"SURVIVED"})
NO_COVERAGE_STATUS = "NO_COVERAGE"
NON_VIABLE_STATUS = "NON_VIABLE"

STATUS_LEGEND = (
    "Status legend: detected = KILLED | TIMED_OUT | MEMORY_ERROR | RUN_ERROR; "
    "not detected = SURVIVED | NO_COVERAGE; excluded from denominators = NON_VIABLE. "
    "Mutation score = detected / (total - non_viable). "
    "Test strength = detected / (total - no_coverage - non_viable)."
)

_JUNIT5_CLS_RE = re.compile(r"\[class:([^\]]+)\]")
_JUNIT5_METH_RE = re.compile(r"\[(?:method|test-template):([^\]]+)\]")


def format_pit_test_name(raw: str) -> str:
    """Turn PIT's JUnit 5/4 test ID into `SimpleClass.method` for display."""
    s = (raw or "").strip()
    if not s:
        return ""
    cm = _JUNIT5_CLS_RE.search(s)
    mm = _JUNIT5_METH_RE.search(s)
    if cm and mm:
        cls_simple = cm.group(1).rsplit(".", 1)[-1]
        meth = mm.group(1).split("(", 1)[0]
        return f"{cls_simple}.{meth}"
    # JUnit 4 style: com.acme.FooTest.bar(com.acme.FooTest) or com.acme.FooTest.bar
    base = s.split("(", 1)[0]
    parts = base.split(".")
    if len(parts) >= 2:
        return f"{parts[-2]}.{parts[-1]}"
    return base


def _split_test_list(raw: Optional[str]) -> tuple[str, ...]:
    if not raw:
        return ()
    items: list[str] = []
    for chunk in re.split(r"[|\n]+", raw):
        c = chunk.strip()
        if c and c not in items:
            items.append(c)
    return tuple(items)


@dataclass(frozen=True)
class PitMutant:
    detected: bool
    status: str
    number_of_tests_run: int
    source_file: str
    mutated_class: str
    mutated_method: str
    method_description: str
    line_number: int
    mutator: str
    description: str
    killing_tests: tuple[str, ...] = ()
    succeeding_tests: tuple[str, ...] = ()
    covering_tests: tuple[str, ...] = ()

    @property
    def mutator_short(self) -> str:
        return self.mutator.rsplit(".", 1)[-1] if "." in self.mutator else self.mutator

    @property
    def is_detected(self) -> bool:
        return self.status in DETECTED_STATUSES or self.detected

    @property
    def has_coverage(self) -> bool:
        return self.status not in (NO_COVERAGE_STATUS, NON_VIABLE_STATUS)


@dataclass
class MutationStats:
    total: int = 0
    detected: int = 0
    killed: int = 0
    survived: int = 0
    no_coverage: int = 0
    timed_out: int = 0
    memory_error: int = 0
    run_error: int = 0
    non_viable: int = 0

    def add(self, mutant: PitMutant) -> None:
        self.total += 1
        st = mutant.status
        if st == "KILLED":
            self.killed += 1
        elif st == "SURVIVED":
            self.survived += 1
        elif st == "NO_COVERAGE":
            self.no_coverage += 1
        elif st == "TIMED_OUT":
            self.timed_out += 1
        elif st == "MEMORY_ERROR":
            self.memory_error += 1
        elif st == "RUN_ERROR":
            self.run_error += 1
        elif st == "NON_VIABLE":
            self.non_viable += 1
        if mutant.is_detected:
            self.detected += 1

    @property
    def viable(self) -> int:
        return max(0, self.total - self.non_viable)

    @property
    def covered_viable(self) -> int:
        return max(0, self.total - self.no_coverage - self.non_viable)

    @property
    def mutation_score_pct(self) -> float:
        v = self.viable
        return (self.detected / v * 100.0) if v > 0 else 0.0

    @property
    def test_strength_pct(self) -> float:
        cv = self.covered_viable
        return (self.detected / cv * 100.0) if cv > 0 else 0.0


@dataclass
class PitReport:
    path: Path
    partial: bool
    has_full_matrix: bool
    mutants: list[PitMutant] = field(default_factory=list)
    totals: MutationStats = field(default_factory=MutationStats)
    by_class: dict[str, MutationStats] = field(default_factory=dict)
    by_method: dict[tuple[str, str, str], list[PitMutant]] = field(default_factory=dict)
    survivors_by_mutator: Counter[str] = field(default_factory=Counter)


def parse_pit_xml(path: Path) -> PitReport:
    """Parse a PIT `mutations.xml` report (supporting both fullMutationMatrix=true and false)."""
    root = parse_xml_safe(path, allow_entity_free_doctype=False)
    if root.tag != "mutations":
        raise SafetyError(f"❌ Not a PIT mutations.xml file (root tag <{root.tag}>): {path}")

    partial = root.attrib.get("partial", "").lower() == "true"
    has_matrix = False
    mutants: list[PitMutant] = []
    totals = MutationStats()
    by_class: dict[str, MutationStats] = {}
    by_method: dict[tuple[str, str, str], list[PitMutant]] = {}
    surv_mut: Counter[str] = Counter()

    for m_el in root.findall("mutation"):
        status = (m_el.attrib.get("status") or "").strip()
        detected = (m_el.attrib.get("detected") or "").strip().lower() == "true"
        num_tests = int(m_el.attrib.get("numberOfTestsRun") or 0)

        killing_el = m_el.find("killingTests")
        succ_el = m_el.find("succeedingTests")
        cov_el = m_el.find("coveringTests")
        if killing_el is not None or succ_el is not None or cov_el is not None:
            has_matrix = True

        killing_raw = killing_el.text if killing_el is not None else m_el.findtext("killingTest")
        succ_raw = succ_el.text if succ_el is not None else ""
        cov_raw = cov_el.text if cov_el is not None else ""

        mut_cls = (m_el.findtext("mutatedClass") or "").strip()
        mut_meth = (m_el.findtext("mutatedMethod") or "").strip()
        mut_desc = (m_el.findtext("methodDescription") or "").strip()
        mutator = (m_el.findtext("mutator") or "").strip()

        pm = PitMutant(
            detected=detected,
            status=status,
            number_of_tests_run=num_tests,
            source_file=(m_el.findtext("sourceFile") or "").strip(),
            mutated_class=mut_cls,
            mutated_method=mut_meth,
            method_description=mut_desc,
            line_number=int(m_el.findtext("lineNumber") or 0),
            mutator=mutator,
            description=(m_el.findtext("description") or "").strip(),
            killing_tests=_split_test_list(killing_raw),
            succeeding_tests=_split_test_list(succ_raw),
            covering_tests=_split_test_list(cov_raw),
        )
        mutants.append(pm)
        totals.add(pm)
        by_class.setdefault(mut_cls, MutationStats()).add(pm)
        by_method.setdefault((mut_cls, mut_meth, mut_desc), []).append(pm)
        if status == "SURVIVED":
            surv_mut[pm.mutator_short] += 1

    return PitReport(
        path=path,
        partial=partial,
        has_full_matrix=has_matrix,
        mutants=mutants,
        totals=totals,
        by_class=by_class,
        by_method=by_method,
        survivors_by_mutator=surv_mut,
    )


@dataclass(frozen=True)
class DescartesMutant:
    operator: str
    result: str  # "detected" | "not-detected" | "not-covered"
    detected_by: tuple[str, ...]


@dataclass
class DescartesMethod:
    file: str
    line: int
    class_fqcn: str
    name: str
    desc: str
    classification: str  # "pseudo-tested" | "partially-tested" | "tested" | "not-covered"
    mutations: tuple[DescartesMutant, ...]
    tests: tuple[str, ...]

    @property
    def display_signature(self) -> str:
        params_str, _ = format_jvm_descriptor(self.desc)
        simple = self.class_fqcn.rsplit(".", 1)[-1]
        return f"{simple}.{self.name}{params_str}"


@dataclass
class DescartesReport:
    path: Path
    time_ms: int
    mutators: tuple[str, ...]
    methods: list[DescartesMethod] = field(default_factory=list)
    by_key: dict[tuple[str, str, str], DescartesMethod] = field(default_factory=dict)

    @property
    def pseudo_tested(self) -> list[DescartesMethod]:
        return [m for m in self.methods if m.classification == "pseudo-tested"]

    @property
    def partially_tested(self) -> list[DescartesMethod]:
        return [m for m in self.methods if m.classification == "partially-tested"]


def parse_descartes_json(path: Path) -> DescartesReport:
    """Parse Descartes `methods.json` output."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise SafetyError(f"❌ Invalid JSON in Descartes report '{path}': {exc}") from exc

    if not isinstance(raw, dict) or "methods" not in raw:
        raise SafetyError(f"❌ Not a Descartes methods.json report: {path}")

    methods: list[DescartesMethod] = []
    by_key: dict[tuple[str, str, str], DescartesMethod] = {}
    for entry in raw.get("methods") or []:
        det = entry.get("details") or {}
        pkg = (det.get("package") or "").replace("/", ".").strip(".")
        cls_simple = (det.get("class") or "").strip()
        cls_fqcn = f"{pkg}.{cls_simple}" if pkg else cls_simple
        name = (det.get("name") or "").strip()
        desc = (det.get("desc") or "").strip()

        muts = tuple(
            DescartesMutant(
                operator=str(mu.get("operator") or ""),
                result=str(mu.get("result") or ""),
                detected_by=tuple(str(t) for t in (mu.get("detected-by") or [])),
            )
            for mu in (entry.get("mutations") or [])
        )
        dm = DescartesMethod(
            file=str(det.get("file") or ""),
            line=int(det.get("line") or 0),
            class_fqcn=cls_fqcn,
            name=name,
            desc=desc,
            classification=str(entry.get("classification") or ""),
            mutations=muts,
            tests=tuple(str(t) for t in (entry.get("tests") or [])),
        )
        methods.append(dm)
        by_key[(cls_fqcn, name, desc)] = dm

    return DescartesReport(
        path=path,
        time_ms=int(raw.get("time") or 0),
        mutators=tuple(str(x) for x in (raw.get("mutators") or [])),
        methods=methods,
        by_key=by_key,
    )
