"""
Style-aware JUnit test suggestion generator for surviving/uncovered mutants.

Never writes source files; returns suggested Java test methods as text,
reusing existing arrange snippets (with quoted source lines) and never
inventing expected values by guessing business logic.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from test_gap_mcp.discover import discover_reports
from test_gap_mcp.jacoco import format_jvm_descriptor, parse_jacoco_xml
from test_gap_mcp.mutators import describe_mutant, lookup_mutator
from test_gap_mcp.pit import load_pit_merged, PitMutant, parse_pit_xml
from test_gap_mcp.project import ModuleInfo, TestStack, inspect_project
from test_gap_mcp.source_map import build_source_index, resolve_class_files, strip_comments_and_strings

if TYPE_CHECKING:
    from test_gap_mcp.context import GapContext

_NUM_LITERAL_RE = re.compile(r'(?:new\s+BigDecimal\s*\(\s*"(-?\d+(?:\.\d+)?)"\s*\)|(?<![A-Za-z0-9_])(-?\d+(?:\.\d+)?)(?![A-Za-z0-9_]))')
_VOID_CALL_RE = re.compile(r"\b([a-z_][A-Za-z0-9_]*)\s*\.\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(([^;]*)\)\s*;")
_RETURN_LITERAL_RE = re.compile(r'return\s+("([^"]*)"|true|false|null|-?\d+(?:\.\d+)?)\s*;')
_BOOL_METHOD_CALL_RE = re.compile(r"\b([a-z_][A-Za-z0-9_]*)\s*\.\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*\)")
_IF_COND_RE = re.compile(r"\bif\s*\((.+)\)\s*\{?")


@dataclass
class ArrangeSnippet:
    source_label: str       # e.g. "PriceCalculatorTest.java:10" or "AuditServiceTest.java:13-15"
    lines: list[str]
    target_var: str = "subject"
    mock_vars: dict[str, str] = field(default_factory=dict)  # var_name -> type


@dataclass
class SuggestedTest:
    test_name: str
    target_method: str
    kills_summary: list[str]
    code: str
    arrange_quote: str


@dataclass
class SuggestionPlan:
    repo_root: Path
    class_fqcn: str
    test_class_fqcn: str
    test_file_path: Path
    test_file_exists: bool
    stack: TestStack
    arrange: ArrangeSnippet
    suggestions: list[SuggestedTest]
    notes: list[str] = field(default_factory=list)


def _find_existing_test_file(mod: ModuleInfo, class_fqcn: str) -> Optional[Path]:
    simple = class_fqcn.rsplit(".", 1)[-1]
    pkg_rel = class_fqcn.rpartition(".")[0].replace(".", "/")
    candidates: list[Path] = []
    for troot in mod.test_roots:
        if not troot.is_dir():
            continue
        for suffix in (f"{simple}Test.java", f"{simple}Tests.java", f"{simple}IT.java"):
            if pkg_rel:
                p = troot / pkg_rel / suffix
                if p.is_file():
                    return p
            for found in sorted(troot.rglob(suffix)):
                if found.is_file():
                    return found
        # Fallback: any test file mentioning/instantiating `simple`
        for tf in sorted(troot.rglob("*.java")):
            try:
                txt = tf.read_text(encoding="utf-8", errors="replace")
                if re.search(rf"\b{re.escape(simple)}\b", txt):
                    candidates.append(tf)
            except OSError:
                continue
    return candidates[0] if candidates else None


def _extract_arrange_snippet(
    test_file: Optional[Path],
    class_fqcn: str,
    stack: TestStack,
) -> ArrangeSnippet:
    """Extract field/BeforeEach/local setup lines from an existing test class, quoting exact line numbers."""
    simple = class_fqcn.rsplit(".", 1)[-1]
    if test_file is None or not test_file.is_file():
        var_name = simple[0].lower() + simple[1:] if simple else "subject"
        return ArrangeSnippet(
            source_label="(no existing test file — new fixture)",
            lines=[f"{simple} {var_name} = new {simple}(/* FILL IN: constructor arguments */);"],
            target_var=var_name,
        )

    raw_lines = test_file.read_text(encoding="utf-8", errors="replace").splitlines()
    stripped_lines = strip_comments_and_strings("\n".join(raw_lines)).splitlines()

    mock_vars: dict[str, str] = {}
    target_var = ""
    quoted_lines: list[str] = []
    quoted_nums: list[int] = []

    # 1. Check class-level field initialisers (stop at first @Test / @Before* annotation)
    for idx, sln in enumerate(stripped_lines):
        if re.search(r"@(?:Test|ParameterizedTest|BeforeEach|Before)\b", sln):
            break
        m_field = re.search(rf"\b{re.escape(simple)}\s+([a-z_][A-Za-z0-9_]*)\s*=", sln)
        if m_field:
            target_var = m_field.group(1)
            raw_ln = raw_lines[idx].strip()
            cleaned = re.sub(r"^(?:private|protected|public)\s+(?:final\s+)?", "", raw_ln)
            quoted_lines.append(cleaned)
            quoted_nums.append(idx + 1)
        mm_field = re.search(r"\b([A-Z][A-Za-z0-9_]*)\s+([a-z_][A-Za-z0-9_]*)\s*=.*mock\(", raw_lines[idx])
        if mm_field:
            mock_vars[mm_field.group(2)] = mm_field.group(1)
            raw_ln = re.sub(r"^(?:private|protected|public)\s+(?:final\s+)?", "", raw_lines[idx].strip())
            if raw_ln not in quoted_lines:
                quoted_lines.append(raw_ln)
                quoted_nums.append(idx + 1)

    # 2. Check @BeforeEach / @Before block
    if not quoted_lines:
        for idx, sln in enumerate(stripped_lines):
            if re.search(r"@Before(?:Each)?\b", sln):
                for j in range(idx + 1, min(len(stripped_lines), idx + 12)):
                    if "{" in stripped_lines[j]:
                        depth = 0
                        for k in range(j, min(len(stripped_lines), j + 20)):
                            depth += stripped_lines[k].count("{") - stripped_lines[k].count("}")
                            if k > j and depth > 0:
                                ln_txt = raw_lines[k].strip()
                                if ln_txt:
                                    quoted_lines.append(ln_txt)
                                    quoted_nums.append(k + 1)
                            if depth <= 0 and k > j:
                                break
                        break
                if quoted_lines:
                    break

    # 3. Check first @Test method for `mock(...)` and `new <Simple>(...)` arrange lines
    if not quoted_lines:
        in_test = False
        depth = 0
        for idx, sln in enumerate(stripped_lines):
            if re.search(r"@Test\b", sln):
                in_test = True
                continue
            if in_test:
                depth += sln.count("{") - sln.count("}")
                mm = re.search(r"\b([A-Z][A-Za-z0-9_]*)\s+([a-z_][A-Za-z0-9_]*)\s*=\s*.*mock\(", raw_lines[idx])
                if mm:
                    mock_vars[mm.group(2)] = mm.group(1)
                    quoted_lines.append(raw_lines[idx].strip())
                    quoted_nums.append(idx + 1)
                mt = re.search(rf"\b{re.escape(simple)}\s+([a-z_][A-Za-z0-9_]*)\s*=\s*new\s+{re.escape(simple)}\b", raw_lines[idx])
                if mt:
                    target_var = mt.group(1)
                    quoted_lines.append(raw_lines[idx].strip())
                    quoted_nums.append(idx + 1)
                if depth <= 0 and len(quoted_lines) >= 1 and "{" not in sln and "}" in sln:
                    break
                if len(quoted_lines) >= 4:
                    break

    if not target_var:
        target_var = simple[0].lower() + simple[1:] if simple else "subject"
    if not quoted_lines:
        quoted_lines = [f"{simple} {target_var} = new {simple}(/* FILL IN: constructor arguments */);"]
        label = f"{test_file.name} (default constructor)"
    else:
        rng = f"{quoted_nums[0]}" if len(quoted_nums) == 1 else f"{quoted_nums[0]}–{quoted_nums[-1]}"
        label = f"{test_file.name}:{rng}"

    return ArrangeSnippet(
        source_label=label,
        lines=quoted_lines,
        target_var=target_var,
        mock_vars=mock_vars,
    )


def _format_assert_call(
    actual_expr: str,
    expected_expr: str,
    return_type: str,
    stack: TestStack,
    *,
    is_boolean: bool = False,
    expected_bool: bool = True,
) -> str:
    lib = stack.primary_assertion
    if is_boolean:
        if lib == "assertj":
            return f"assertThat({actual_expr}).{'isTrue' if expected_bool else 'isFalse'}();"
        if lib == "hamcrest":
            return f"assertThat({actual_expr}, is({str(expected_bool).lower()}));"
        return f"{'assertTrue' if expected_bool else 'assertFalse'}({actual_expr});"

    if return_type == "BigDecimal":
        if lib == "assertj":
            return f"assertThat({actual_expr}).isEqualByComparingTo({expected_expr});"
        if lib == "hamcrest":
            return f"assertThat({actual_expr}.compareTo({expected_expr}), is(0));"
        return f"assertEquals(0, {actual_expr}.compareTo({expected_expr}));"

    if lib == "assertj":
        return f"assertThat({actual_expr}).isEqualTo({expected_expr});"
    if lib == "hamcrest":
        return f"assertThat({actual_expr}, is({expected_expr}));"
    return f"assertEquals({expected_expr}, {actual_expr});"


def _render_test_method(
    name: str,
    arrange: ArrangeSnippet,
    body_lines: list[str],
    stack: TestStack,
) -> str:
    fw = stack.primary_framework
    sig = f"public void {name}()" if fw == "junit4" else f"void {name}()"
    lines = [
        "    @Test",
        f"    {sig} {{",
        f"        // Arrange (from {arrange.source_label})",
    ]
    for aln in arrange.lines:
        lines.append(f"        {aln}")
    lines.append("")
    for bln in body_lines:
        lines.append(f"        {bln}")
    lines.append("    }")
    return "\n".join(lines)


def _build_param_placeholders(param_types: list[str]) -> list[str]:
    placeholders: list[str] = []
    for idx, pt in enumerate(param_types, start=1):
        if pt == "BigDecimal":
            placeholders.append(f'/* FILL IN: {pt} arg{idx} */ new BigDecimal("100.00")')
        elif pt in ("int", "long", "short", "byte"):
            placeholders.append(f"/* FILL IN: {pt} arg{idx} */ 0")
        elif pt in ("double", "float"):
            placeholders.append(f"/* FILL IN: {pt} arg{idx} */ 0.0")
        elif pt == "boolean":
            placeholders.append("true")
        elif pt == "String":
            placeholders.append(f'/* FILL IN: String arg{idx} */ "VALUE"')
        else:
            placeholders.append(f"/* FILL IN: {pt} arg{idx} */ null")
    return placeholders


def _boundary_neighbors(raw_num: str, is_bigdecimal: bool) -> tuple[str, str, str]:
    """Return `(below, exact, above)` string representations for a boundary literal."""
    if "." in raw_num or is_bigdecimal:
        val = float(raw_num)
        below = f"{val - 0.01:.2f}" if val >= 0.01 else f"{val - 1:.2f}"
        exact = f"{val:.2f}" if "." in raw_num else raw_num
        above = f"{val + 0.01:.2f}"
        return below, exact, above
    iv = int(raw_num)
    return str(iv - 1), str(iv), str(iv + 1)


def _suggest_for_method_mutants(
    meth_name: str,
    meth_desc: str,
    mutants: list[PitMutant],
    src_lines: list[str],
    arrange: ArrangeSnippet,
    stack: TestStack,
) -> list[SuggestedTest]:
    params_str, ret_type = format_jvm_descriptor(meth_desc)
    param_types = [p.strip() for p in params_str[1:-1].split(",") if p.strip()] if params_str != "()" else []
    suggestions: list[SuggestedTest] = []

    # Group mutants by theme: boundary checks, void side-effects, conditionals/branches, math/return
    boundary_muts: list[PitMutant] = []
    void_muts: list[PitMutant] = []
    branch_muts: list[PitMutant] = []
    other_muts: list[PitMutant] = []

    for m in sorted(mutants, key=lambda x: x.line_number):
        entry = lookup_mutator(m.mutator)
        sid = entry.short_id if entry else ""
        if sid == "CONDITIONALS_BOUNDARY":
            boundary_muts.append(m)
        elif sid in ("VOID_METHOD_CALLS", "DESCARTES_VOID"):
            void_muts.append(m)
        elif sid.startswith("REMOVE_CONDITIONALS_") or sid in ("NEGATE_CONDITIONALS", "EXPERIMENTAL_SWITCH"):
            branch_muts.append(m)
        else:
            other_muts.append(m)

    # 1. Void method call removed -> Mockito verify(...) or state assertion
    if void_muts:
        m0 = void_muts[0]
        src_ln = src_lines[m0.line_number - 1] if 0 < m0.line_number <= len(src_lines) else ""
        cm = _VOID_CALL_RE.search(src_ln)
        args_expr = ", ".join(_build_param_placeholders(param_types))
        call_stmt = f"{arrange.target_var}.{meth_name}({args_expr});"
        body: list[str] = [
            "// Act",
            call_stmt,
            "",
            "// Assert side effect",
        ]
        if cm and "mockito" in stack.libraries:
            recv, called_m, called_args = cm.group(1), cm.group(2), cm.group(3).strip()
            mock_target = recv if recv in arrange.mock_vars else f"/* FILL IN: mock {recv} */ {recv}"
            body.append(f"verify({mock_target}).{called_m}(/* FILL IN: expected argument matching `{called_args}` */);")
        else:
            body.append("// /* FILL IN: assert observable state change from this void call */")
        kills = [f"line {m.line_number}: {describe_mutant(m.mutator, m.description, src_ln, m.ordinal, m.siblings)[0]}" for m in void_muts]
        cap_m = meth_name[0].upper() + meth_name[1:]
        suggestions.append(
            SuggestedTest(
                test_name=f"{meth_name}PerformsExpectedSideEffect",
                target_method=f"{meth_name}{params_str}",
                kills_summary=kills,
                code=_render_test_method(f"{meth_name}PerformsExpectedSideEffect", arrange, body, stack),
                arrange_quote=arrange.source_label,
            )
        )

    # 2. Boundary mutants -> test below / exact / above boundary
    seen_bounds: set[str] = set()
    for bm in boundary_muts:
        src_ln = src_lines[bm.line_number - 1] if 0 < bm.line_number <= len(src_lines) else ""
        lit_m = _NUM_LITERAL_RE.search(src_ln)
        raw_num = (lit_m.group(1) or lit_m.group(2)) if lit_m else ""
        if not raw_num or raw_num in seen_bounds:
            continue
        seen_bounds.add(raw_num)

        has_bd = "BigDecimal" in param_types
        below, exact, above = _boundary_neighbors(raw_num, has_bd)
        base_args = _build_param_placeholders(param_types)
        num_idx = next((i for i, pt in enumerate(param_types) if pt in ("BigDecimal", "int", "long", "double", "float")), 0)

        def _arg_for(val_s: str) -> str:
            if num_idx < len(param_types) and param_types[num_idx] == "BigDecimal":
                return f'new BigDecimal("{val_s}")'
            return val_s

        args_below = list(base_args)
        args_exact = list(base_args)
        args_above = list(base_args)
        if base_args:
            args_below[num_idx] = _arg_for(below)
            args_exact[num_idx] = _arg_for(exact)
            args_above[num_idx] = _arg_for(above)

        is_bool = ret_type == "boolean"
        body = [
            f"// Boundary extracted from line {bm.line_number}: `{src_ln.strip()}`",
            f"// Expected values depend on business rules — fill in from requirement before running:",
        ]
        for tag, args_list in (("Below", args_below), ("AtBoundary", args_exact), ("Above", args_above)):
            res_var = f"result{tag}"
            exp_var = f"expected{tag}"
            body.append(f"{ret_type} {res_var} = {arrange.target_var}.{meth_name}({', '.join(args_list)});")
            if is_bool:
                body.append(f"boolean {exp_var} = /* FILL IN: true or false for {tag.lower()} ({args_list[num_idx]}) */;")
                body.append(_format_assert_call(res_var, exp_var, ret_type, stack))
            else:
                body.append(f"{ret_type} {exp_var} = /* FILL IN: expected {ret_type} for {args_list[num_idx]} */;")
                body.append(_format_assert_call(res_var, exp_var, ret_type, stack))

        clean_tag = raw_num.replace(".", "_").replace("-", "Neg")
        tname = f"{meth_name}ChecksBoundaryAt{clean_tag}"
        meaning, _ = describe_mutant(bm.mutator, bm.description, src_ln, bm.ordinal, bm.siblings)
        suggestions.append(
            SuggestedTest(
                test_name=tname,
                target_method=f"{meth_name}{params_str}",
                kills_summary=[f"line {bm.line_number}: {meaning}"],
                code=_render_test_method(tname, arrange, body, stack),
                arrange_quote=arrange.source_label,
            )
        )

    # 3. Branch / conditional / math / rounding mutants
    remaining = branch_muts + other_muts
    if remaining and not void_muts:
        # Group by line number so one clear test covers the distinct unchecked branches/rounding
        by_line: dict[int, list[PitMutant]] = {}
        for m in remaining:
            # Skip boundary lines already handled unless there are non-boundary mutants on other lines
            by_line.setdefault(m.line_number, []).append(m)

        # Pick up to 3 distinct branch/math/rounding lines so RoundingMode on return line is included
        branch_items = sorted(by_line.items())
        for idx_b, (ln_no, mlist) in enumerate(branch_items[:3], start=1):
            src_ln = src_lines[ln_no - 1] if 0 < ln_no <= len(src_lines) else ""
            # Check if this line is a VIP / boolean / null / RoundingMode line
            args_list = _build_param_placeholders(param_types)
            hint_comment = f"// Targets line {ln_no}: `{src_ln.strip()}`"
            tname = f"{meth_name}VerifiesBranchAtLine{ln_no}"

            if "RoundingMode" in src_ln:
                tname = f"{meth_name}AppliesExpectedRounding"
                if param_types and param_types[0] == "BigDecimal":
                    args_list[0] = 'new BigDecimal("100.05")'
                hint_comment = f"// Exercises rounding at line {ln_no}: `{src_ln.strip()}` (e.g. fractional cents)"
            elif _BOOL_METHOD_CALL_RE.search(src_ln) or "boolean" in src_ln or "vip" in src_ln.lower():
                tname = f"{meth_name}HandlesConditionalBranchAtLine{ln_no}"
                hint_comment = f"// Test both true and false outcomes of `{src_ln.strip()}` (line {ln_no})"

            body = [
                hint_comment,
                f"{ret_type} actual = {arrange.target_var}.{meth_name}({', '.join(args_list)});" if ret_type != "void"
                else f"{arrange.target_var}.{meth_name}({', '.join(args_list)});",
            ]
            if ret_type != "void":
                body.append(f"{ret_type} expectedResult = /* FILL IN: expected {ret_type} from requirement */;")
                body.append(_format_assert_call("actual", "expectedResult", ret_type, stack))
            else:
                body.append("// /* FILL IN: assert side effect */")

            kills = [f"line {m.line_number}: {describe_mutant(m.mutator, m.description, src_ln, m.ordinal, m.siblings)[0]}" for m in mlist]
            suggestions.append(
                SuggestedTest(
                    test_name=tname,
                    target_method=f"{meth_name}{params_str}",
                    kills_summary=kills,
                    code=_render_test_method(tname, arrange, body, stack),
                    arrange_quote=arrange.source_label,
                )
            )

    # Ensure if there were ONLY boundary mutants on a method with return value but no lit extracted, still emit 1 test
    if not suggestions and mutants:
        args_list = _build_param_placeholders(param_types)
        body = [
            f"{ret_type} actual = {arrange.target_var}.{meth_name}({', '.join(args_list)});" if ret_type != "void"
            else f"{arrange.target_var}.{meth_name}({', '.join(args_list)});",
        ]
        if ret_type != "void":
            body.append(f"{ret_type} expectedResult = /* FILL IN: expected {ret_type} from requirement */;")
            body.append(_format_assert_call("actual", "expectedResult", ret_type, stack))
        kills = [
            f"line {m.line_number}: {describe_mutant(m.mutator, m.description, src_lines[m.line_number - 1] if 0 < m.line_number <= len(src_lines) else '', m.ordinal, m.siblings)[0]}"
            for m in mutants[:4]
        ]
        tname = f"{meth_name}AssertsComputedResult"
        suggestions.append(
            SuggestedTest(
                test_name=tname,
                target_method=f"{meth_name}{params_str}",
                kills_summary=kills,
                code=_render_test_method(tname, arrange, body, stack),
                arrange_quote=arrange.source_label,
            )
        )

    return suggestions


def _suggest_from_source_only(
    src_lines: list[str],
    arrange: ArrangeSnippet,
    stack: TestStack,
    method_filter: str = "",
) -> list[SuggestedTest]:
    """Fallback suggestions when no PIT report exists yet for the class (e.g. billing module)."""
    suggestions: list[SuggestedTest] = []
    stripped = strip_comments_and_strings("\n".join(src_lines)).splitlines()
    meth_re = re.compile(
        r"^\s*public\s+(?:static\s+)?([A-Za-z0-9_<>\[\]]+)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*\{"
    )
    for idx, ln in enumerate(stripped):
        mm = meth_re.search(ln)
        if not mm:
            continue
        ret_type, mname, params_raw = mm.group(1), mm.group(2), mm.group(3).strip()
        if method_filter and mname != method_filter:
            continue
        param_types = [p.strip().split()[0] for p in params_raw.split(",") if p.strip()] if params_raw else []
        args_list = _build_param_placeholders(param_types)

        # Look for null guard inside method body
        body_block = "\n".join(stripped[idx : min(len(stripped), idx + 20)])
        if "== null" in body_block and param_types:
            null_args = ["null" if i == 0 else a for i, a in enumerate(args_list)]
            lit_m = _RETURN_LITERAL_RE.search(body_block)
            body = [f"// Covers null-input guard near line {idx + 1}"]
            if lit_m:
                exp = lit_m.group(1)
                body.append(f"{ret_type} actual = {arrange.target_var}.{mname}({', '.join(null_args)});")
                body.append(_format_assert_call("actual", exp, ret_type, stack))
            else:
                body.append(f"{ret_type} actual = {arrange.target_var}.{mname}({', '.join(null_args)});")
                body.append(f"{ret_type} expectedResult = /* FILL IN: expected {ret_type} on null input */;")
                body.append(_format_assert_call("actual", "expectedResult", ret_type, stack))
            tname = f"{mname}HandlesNullInput"
            suggestions.append(
                SuggestedTest(
                    test_name=tname,
                    target_method=f"{mname}({', '.join(param_types)})",
                    kills_summary=[f"line {idx + 1}: null-check branch (no PIT report yet)"],
                    code=_render_test_method(tname, arrange, body, stack),
                    arrange_quote=arrange.source_label,
                )
            )
    return suggestions


def generate_test_suggestions(
    repo_path: str | Path,
    class_name: str,
    ctx: "GapContext",
    *,
    method: str = "",
    mutations: str = "",
) -> SuggestionPlan:
    """Build concrete JUnit test method suggestions in the project's own style."""
    disc = discover_reports(repo_path, ctx, mutations_override=mutations)
    repo_root = disc.project.repo_root
    index = build_source_index(repo_root, ctx)

    resolved_fqcn = class_name.strip().replace("/", ".")
    src_files = resolve_class_files(resolved_fqcn, index)
    if "." not in resolved_fqcn and src_files:
        for fq, paths in index.class_to_files.items():
            if src_files[0] in paths and fq.endswith(f".{resolved_fqcn}"):
                resolved_fqcn = fq
                break
    src_path = src_files[0] if src_files else None
    src_lines = src_path.read_text(encoding="utf-8", errors="replace").splitlines() if src_path and src_path.is_file() else []

    # Determine owning module & test stack
    owning_mod: ModuleInfo = disc.project.modules[0]
    for m in disc.project.modules:
        if src_path and src_path.is_relative_to(m.root):
            owning_mod = m
            break
    stack = owning_mod.test_stack

    existing_test = _find_existing_test_file(owning_mod, resolved_fqcn)
    simple = resolved_fqcn.rsplit(".", 1)[-1]
    pkg = resolved_fqcn.rpartition(".")[0]
    if existing_test is not None:
        test_file_path = existing_test
        test_cls_fqcn = f"{pkg}.{existing_test.stem}" if pkg else existing_test.stem
        test_exists = True
    else:
        troot = owning_mod.test_roots[0] if owning_mod.test_roots else (owning_mod.root / "src" / "test" / "java")
        pkg_dir = Path(*pkg.split(".")) if pkg else Path(".")
        test_file_path = troot / pkg_dir / f"{simple}Test.java"
        test_cls_fqcn = f"{pkg}.{simple}Test" if pkg else f"{simple}Test"
        test_exists = False

    arrange = _extract_arrange_snippet(existing_test, resolved_fqcn, stack)

    # Gather surviving (and optionally NO_COVERAGE if method explicitly named) mutants
    method_filter = method.strip().split("(", 1)[0].strip()
    by_method_key: dict[tuple[str, str], list[PitMutant]] = {}
    has_pit_for_class = False
    for mr in disc.modules:
        if mr.pit is None:
            continue
        prep = load_pit_merged(mr.pit.path, mr.pit.older)
        for (mcls, mmeth, mdesc), mlist in prep.by_method.items():
            if mcls == resolved_fqcn or mcls.endswith(f".{resolved_fqcn}"):
                has_pit_for_class = True
                if method_filter and mmeth != method_filter:
                    continue
                surv = [m for m in mlist if m.status == "SURVIVED"]
                if surv:
                    by_method_key.setdefault((mmeth, mdesc), []).extend(surv)
                elif method_filter:
                    # If user specifically asked for an uncovered method, use NO_COVERAGE mutants
                    nocov = [m for m in mlist if m.status == "NO_COVERAGE"]
                    if nocov:
                        by_method_key.setdefault((mmeth, mdesc), []).extend(nocov)

    notes: list[str] = []
    suggestions: list[SuggestedTest] = []
    if by_method_key:
        for (mmeth, mdesc), mlist in sorted(by_method_key.items()):
            suggestions.extend(_suggest_for_method_mutants(mmeth, mdesc, mlist, src_lines, arrange, stack))
    elif not has_pit_for_class and src_lines:
        notes.append("ℹ️ No PIT report found for this class — suggestions derived from source branches; run testgap_run_mutations to verify.")
        suggestions = _suggest_from_source_only(src_lines, arrange, stack, method_filter=method_filter)

    return SuggestionPlan(
        repo_root=repo_root,
        class_fqcn=resolved_fqcn,
        test_class_fqcn=test_cls_fqcn,
        test_file_path=test_file_path,
        test_file_exists=test_exists,
        stack=stack,
        arrange=arrange,
        suggestions=suggestions,
        notes=notes,
    )
