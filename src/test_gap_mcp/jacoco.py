"""
JaCoCo XML report reader: per-method & per-line coverage, line ranges, CRAP scores,
JVM descriptor formatting, and inner-class / lambda roll-up.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from test_gap_mcp.safety import parse_xml_safe

_PRIMITIVES = {
    "Z": "boolean",
    "B": "byte",
    "C": "char",
    "S": "short",
    "I": "int",
    "J": "long",
    "F": "float",
    "D": "double",
    "V": "void",
}


def _parse_one_jvm_type(desc: str, idx: int) -> tuple[str, int]:
    arrays = 0
    while idx < len(desc) and desc[idx] == "[":
        arrays += 1
        idx += 1
    if idx >= len(desc):
        return "?", idx
    ch = desc[idx]
    if ch in _PRIMITIVES:
        base = _PRIMITIVES[ch]
        idx += 1
    elif ch == "L":
        semi = desc.find(";", idx)
        if semi == -1:
            base = desc[idx + 1 :].replace("/", ".")
            idx = len(desc)
        else:
            fq = desc[idx + 1 : semi].replace("/", ".")
            base = fq.rsplit(".", 1)[-1].replace("$", ".")
            idx = semi + 1
    else:
        base = ch
        idx += 1
    return base + ("[]" * arrays), idx


def format_jvm_descriptor(desc: str) -> tuple[str, str]:
    """Convert `(Ljava/math/BigDecimal;I)Ljava/math/BigDecimal;` to `('(BigDecimal, int)', 'BigDecimal')`."""
    if not desc or not desc.startswith("("):
        return "()", "void"
    close = desc.find(")")
    if close == -1:
        return "()", "void"
    params_raw = desc[1:close]
    ret_raw = desc[close + 1 :]
    params: list[str] = []
    i = 0
    while i < len(params_raw):
        t, i = _parse_one_jvm_type(params_raw, i)
        params.append(t)
    ret, _ = _parse_one_jvm_type(ret_raw, 0) if ret_raw else ("void", 0)
    return f"({', '.join(params)})", ret


def format_method_display(class_fqcn: str, method_name: str, desc: str) -> str:
    """Format constructor/clinit/normal method into readable `ClassName.method(Arg1, Arg2)`."""
    simple_cls = class_fqcn.rsplit(".", 1)[-1]
    params_str, _ = format_jvm_descriptor(desc)
    if method_name == "<init>":
        return f"{simple_cls}{params_str}"
    if method_name == "<clinit>":
        return f"{simple_cls}.static {{}}"
    return f"{simple_cls}.{method_name}{params_str}"


def _extract_lambda_enclosing_method(method_name: str) -> str:
    """For `lambda$applyDiscount$0`, return `applyDiscount`; else `method_name`."""
    if method_name.startswith("lambda$"):
        rest = method_name[len("lambda$") :]
        parts = rest.split("$")
        if parts and parts[0]:
            if parts[0] == "new":
                return "<init>"
            return parts[0]
    return method_name


@dataclass(frozen=True)
class Counter:
    missed: int = 0
    covered: int = 0

    @property
    def total(self) -> int:
        return self.missed + self.covered

    @property
    def ratio(self) -> float:
        t = self.total
        return (self.covered / t) if t > 0 else 1.0

    @property
    def pct(self) -> float:
        return self.ratio * 100.0


@dataclass(frozen=True)
class LineCoverage:
    nr: int
    mi: int  # missed instructions
    ci: int  # covered instructions
    mb: int  # missed branches
    cb: int  # covered branches

    @property
    def status(self) -> str:
        """Return 'covered', 'partial', or 'missed'."""
        if self.ci == 0:
            return "missed"
        if self.mb > 0:
            return "partial"
        return "covered"

    @property
    def mark(self) -> str:
        st = self.status
        if st == "covered":
            return "✔"
        if st == "partial":
            return "◐"
        return "✘"


@dataclass
class JacocoMethod:
    package: str
    class_fqcn: str
    source_file: str
    name: str
    desc: str
    first_line: int
    end_line: int
    instructions: Counter = field(default_factory=Counter)
    branches: Counter = field(default_factory=Counter)
    lines: Counter = field(default_factory=Counter)
    complexity: Counter = field(default_factory=Counter)
    methods: Counter = field(default_factory=Counter)
    is_lambda: bool = False
    is_inner_class: bool = False
    enclosing_class: str = ""
    enclosing_method: str = ""

    @property
    def total_complexity(self) -> int:
        return max(1, self.complexity.total)

    @property
    def line_pct(self) -> float:
        return self.lines.pct

    @property
    def branch_pct(self) -> Optional[float]:
        return self.branches.pct if self.branches.total > 0 else None

    @property
    def crap_score(self) -> float:
        """CRAP = comp^2 * (1 - cov)^3 + comp (Savoia & Evans, 2007)."""
        comp = float(self.total_complexity)
        cov = self.branches.ratio if self.branches.total > 0 else self.lines.ratio
        return (comp ** 2) * ((1.0 - cov) ** 3) + comp

    @property
    def display_signature(self) -> str:
        params_str, ret_str = format_jvm_descriptor(self.desc)
        if self.name == "<init>":
            simple = self.class_fqcn.rsplit(".", 1)[-1]
            return f"{simple}{params_str}"
        if self.name == "<clinit>":
            return "static {}"
        return f"{self.name}{params_str} -> {ret_str}"

    @property
    def short_signature(self) -> str:
        params_str, _ = format_jvm_descriptor(self.desc)
        simple = (self.enclosing_class or self.class_fqcn).rsplit(".", 1)[-1]
        if self.name == "<init>":
            return f"{simple}{params_str}"
        if self.name == "<clinit>":
            return f"{simple}.static {{}}"
        return f"{simple}.{self.name}{params_str}"


@dataclass
class JacocoClass:
    package: str
    fqcn: str
    source_file: str
    instructions: Counter = field(default_factory=Counter)
    branches: Counter = field(default_factory=Counter)
    lines: Counter = field(default_factory=Counter)
    complexity: Counter = field(default_factory=Counter)
    methods_counter: Counter = field(default_factory=Counter)
    methods: list[JacocoMethod] = field(default_factory=list)


@dataclass
class JacocoReport:
    path: Path
    name: str
    packages: dict[str, dict[str, Counter]] = field(default_factory=dict)
    classes: dict[str, JacocoClass] = field(default_factory=dict)
    methods: list[JacocoMethod] = field(default_factory=list)
    source_lines: dict[tuple[str, str], dict[int, LineCoverage]] = field(default_factory=dict)  # (pkg, sourcefile) -> {nr: LineCoverage}
    totals: dict[str, Counter] = field(default_factory=dict)

    def lines_for(self, package: str, source_file: str) -> dict[int, LineCoverage]:
        return self.source_lines.get((package, source_file), {})


def _read_counters(el: ET.Element) -> dict[str, Counter]:
    out: dict[str, Counter] = {}
    for ch in el:
        if ch.tag == "counter":
            ctype = ch.attrib.get("type", "")
            missed = int(ch.attrib.get("missed", "0") or 0)
            covered = int(ch.attrib.get("covered", "0") or 0)
            out[ctype] = Counter(missed=missed, covered=covered)
    return out


def _iter_packages(report_el: ET.Element):
    for ch in report_el:
        if ch.tag == "package":
            yield ch
        elif ch.tag == "group":
            yield from _iter_packages(ch)


def parse_jacoco_xml(path: Path) -> JacocoReport:
    """Parse a JaCoCo XML report safely, computing method line ranges and CRAP scores."""
    root = parse_xml_safe(path, allow_entity_free_doctype=True)
    report_name = root.attrib.get("name", path.stem)
    report = JacocoReport(path=path, name=report_name)
    report.totals = _read_counters(root)

    # Track methods grouped by (pkg, sourcefile) to assign end_line from next method's first_line
    by_sourcefile: dict[tuple[str, str], list[JacocoMethod]] = {}

    for pkg_el in _iter_packages(root):
        pkg_slash = pkg_el.attrib.get("name", "")
        pkg_dot = pkg_slash.replace("/", ".")
        report.packages[pkg_dot] = _read_counters(pkg_el)

        for sf_el in pkg_el.findall("sourcefile"):
            sf_name = sf_el.attrib.get("name", "")
            line_map: dict[int, LineCoverage] = {}
            for ln_el in sf_el.findall("line"):
                nr = int(ln_el.attrib.get("nr", "0") or 0)
                if nr <= 0:
                    continue
                line_map[nr] = LineCoverage(
                    nr=nr,
                    mi=int(ln_el.attrib.get("mi", "0") or 0),
                    ci=int(ln_el.attrib.get("ci", "0") or 0),
                    mb=int(ln_el.attrib.get("mb", "0") or 0),
                    cb=int(ln_el.attrib.get("cb", "0") or 0),
                )
            report.source_lines[(pkg_dot, sf_name)] = line_map

        for cls_el in pkg_el.findall("class"):
            cls_slash = cls_el.attrib.get("name", "")
            cls_fqcn = cls_slash.replace("/", ".")
            sf_name = cls_el.attrib.get("sourcefilename", "")
            cls_ctrs = _read_counters(cls_el)
            is_inner = "$" in cls_fqcn
            enclosing_cls = cls_fqcn.split("$", 1)[0] if is_inner else cls_fqcn

            jcls = JacocoClass(
                package=pkg_dot,
                fqcn=cls_fqcn,
                source_file=sf_name,
                instructions=cls_ctrs.get("INSTRUCTION", Counter()),
                branches=cls_ctrs.get("BRANCH", Counter()),
                lines=cls_ctrs.get("LINE", Counter()),
                complexity=cls_ctrs.get("COMPLEXITY", Counter()),
                methods_counter=cls_ctrs.get("METHOD", Counter()),
            )

            for m_el in cls_el.findall("method"):
                m_name = m_el.attrib.get("name", "")
                m_desc = m_el.attrib.get("desc", "")
                first_line = int(m_el.attrib.get("line", "0") or 0)
                m_ctrs = _read_counters(m_el)
                is_lambda = m_name.startswith("lambda$")
                enc_meth = _extract_lambda_enclosing_method(m_name) if is_lambda else m_name

                jm = JacocoMethod(
                    package=pkg_dot,
                    class_fqcn=cls_fqcn,
                    source_file=sf_name,
                    name=m_name,
                    desc=m_desc,
                    first_line=first_line,
                    end_line=first_line,
                    instructions=m_ctrs.get("INSTRUCTION", Counter()),
                    branches=m_ctrs.get("BRANCH", Counter()),
                    lines=m_ctrs.get("LINE", Counter()),
                    complexity=m_ctrs.get("COMPLEXITY", Counter()),
                    methods=m_ctrs.get("METHOD", Counter()),
                    is_lambda=is_lambda,
                    is_inner_class=is_inner,
                    enclosing_class=enclosing_cls,
                    enclosing_method=enc_meth,
                )
                jcls.methods.append(jm)
                report.methods.append(jm)
                if sf_name and first_line > 0:
                    by_sourcefile.setdefault((pkg_dot, sf_name), []).append(jm)

            report.classes[cls_fqcn] = jcls

    # Compute method end_line ranges clipped to JaCoCo <sourcefile> line entries
    for sf_key, sf_methods in by_sourcefile.items():
        sf_lines = sorted(report.source_lines.get(sf_key, {}).keys())
        max_sf_line = sf_lines[-1] if sf_lines else 0
        sf_methods_sorted = sorted(sf_methods, key=lambda m: m.first_line)
        unique_starts = sorted({m.first_line for m in sf_methods_sorted if m.first_line > 0})

        for m in sf_methods_sorted:
            if m.first_line <= 0:
                continue
            later = [s for s in unique_starts if s > m.first_line]
            bound = (later[0] - 1) if later else max(max_sf_line, m.first_line)
            if sf_lines:
                in_range = [ln for ln in sf_lines if m.first_line <= ln <= bound]
                if in_range:
                    m.end_line = in_range[-1]
                else:
                    m.end_line = bound
            else:
                m.end_line = bound

    return report
