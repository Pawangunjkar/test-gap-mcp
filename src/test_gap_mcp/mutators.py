"""
PIT Gregor & Descartes mutator catalogue: plain-language descriptions,
test ideas, and `testgap://mutators` Markdown rendering.

Verified against `org.pitest.mutationtest.engine.gregor.config.StandardMutatorGroups`
and `MethodMutatorFactory` implementations in `pitest-1.30.2.jar`, plus
`eu.stamp-project:descartes:1.3.4` operators.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class MutatorEntry:
    short_id: str         # PIT config name, e.g. CONDITIONALS_BOUNDARY
    report_class: str     # Full class name or Descartes operator in mutations.xml
    group: str            # "DEFAULTS" | "STRONGER" | "ALL" | "DESCARTES"
    title: str
    meaning: str
    how_to_kill: str
    aliases: tuple[str, ...] = ()


MUTATOR_CATALOGUE: tuple[MutatorEntry, ...] = (
    # ---- PIT DEFAULTS (verified in StandardMutatorGroups, pitest 1.30.2) ----
    MutatorEntry(
        short_id="CONDITIONALS_BOUNDARY",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.ConditionalsBoundaryMutator",
        group="DEFAULTS",
        title="Conditional boundary",
        meaning="Replaces relational boundary operators (`<` <-> `<=`, `>` <-> `>=`).",
        how_to_kill="Add a test at the exact boundary value and values immediately below and above it.",
        aliases=("ConditionalsBoundaryMutator",),
    ),
    MutatorEntry(
        short_id="INCREMENTS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.IncrementsMutator",
        group="DEFAULTS",
        title="Increments",
        meaning="Swaps local variable increments (`++` / `+=`) and decrements (`--` / `-=`).",
        how_to_kill="Assert the resulting counter, index, or accumulator value after the operation or loop.",
        aliases=("IncrementsMutator",),
    ),
    MutatorEntry(
        short_id="INVERT_NEGS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.InvertNegsMutator",
        group="DEFAULTS",
        title="Invert negatives",
        meaning="Removes unary negation (`-x` -> `x`) on numeric values.",
        how_to_kill="Test with non-zero inputs and assert the exact sign and magnitude of the result.",
        aliases=("InvertNegsMutator",),
    ),
    MutatorEntry(
        short_id="MATH",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.MathMutator",
        group="DEFAULTS",
        title="Math operator",
        meaning="Replaces binary arithmetic/bitwise operators (`+` <-> `-`, `*` <-> `/`, `%` -> `*`, `&` <-> `|`, `<<` <-> `>>`).",
        how_to_kill="Assert the exact computed value using inputs where the original and mutated operators differ (avoid 0, 1, or 2+2).",
        aliases=("MathMutator",),
    ),
    MutatorEntry(
        short_id="VOID_METHOD_CALLS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.VoidMethodCallMutator",
        group="DEFAULTS",
        title="Void method call removed",
        meaning="Deletes a call to a `void` method (side effect, audit log, setter, or validator).",
        how_to_kill="Verify the side effect with Mockito `verify(...)` or assert the resulting state change.",
        aliases=("VoidMethodCallMutator",),
    ),
    MutatorEntry(
        short_id="REMOVE_CONDITIONALS_ORDER_ELSE",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.RemoveConditionalMutator_ORDER_ELSE",
        group="DEFAULTS",
        title="Removed order comparison (else branch forced)",
        meaning="Removes an ordering check (`<`, `<=`, `>`, `>=`) and forces execution down the `else` branch.",
        how_to_kill="Add a test that triggers the `if` branch and assert an outcome that differs from the `else` branch.",
        aliases=("RemoveConditionalMutator_ORDER_ELSE",),
    ),
    MutatorEntry(
        short_id="REMOVE_CONDITIONALS_EQUAL_ELSE",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.RemoveConditionalMutator_EQUAL_ELSE",
        group="DEFAULTS",
        title="Removed equality/null check (else branch forced)",
        meaning="Removes an equality/null check (`==`, `!=`) and forces execution down the `else` branch.",
        how_to_kill="Add a test where the equality/null condition holds and assert the distinct result.",
        aliases=("RemoveConditionalMutator_EQUAL_ELSE",),
    ),
    MutatorEntry(
        short_id="EMPTY_RETURNS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.returns.EmptyObjectReturnValsMutator",
        group="DEFAULTS",
        title="Empty return value",
        meaning="Replaces a returned String, Collection, Optional, Map, or array with an empty one (`\"\"`, `[]`, `Optional.empty()`).",
        how_to_kill="Assert the returned contents/value is non-empty and matches the expected data.",
        aliases=("EmptyObjectReturnValsMutator",),
    ),
    MutatorEntry(
        short_id="FALSE_RETURNS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.returns.BooleanFalseReturnValsMutator",
        group="DEFAULTS",
        title="False return value",
        meaning="Replaces a boolean return value with `false`.",
        how_to_kill="Add a positive case and assert `isTrue()` / `assertTrue(...)`.",
        aliases=("BooleanFalseReturnValsMutator",),
    ),
    MutatorEntry(
        short_id="TRUE_RETURNS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.returns.BooleanTrueReturnValsMutator",
        group="DEFAULTS",
        title="True return value",
        meaning="Replaces a boolean return value with `true`.",
        how_to_kill="Add a negative case and assert `isFalse()` / `assertFalse(...)`.",
        aliases=("BooleanTrueReturnValsMutator",),
    ),
    MutatorEntry(
        short_id="NULL_RETURNS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.returns.NullReturnValsMutator",
        group="DEFAULTS",
        title="Null return value",
        meaning="Replaces an object return value with `null`.",
        how_to_kill="Assert the exact expected return value (never `isNotNull()` alone).",
        aliases=("NullReturnValsMutator",),
    ),
    MutatorEntry(
        short_id="PRIMITIVE_RETURNS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.returns.PrimitiveReturnsMutator",
        group="DEFAULTS",
        title="Zero/default primitive return",
        meaning="Replaces a primitive return value (`int`, `long`, `double`, `char`, etc.) with `0`.",
        how_to_kill="Test a case returning a non-zero primitive value and assert the exact result.",
        aliases=("PrimitiveReturnsMutator",),
    ),
    # ---- PIT STRONGER additions (verified in StandardMutatorGroups, pitest 1.30.2) ----
    MutatorEntry(
        short_id="REMOVE_CONDITIONALS_ORDER_IF",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.RemoveConditionalMutator_ORDER_IF",
        group="STRONGER",
        title="Removed order comparison (if branch forced)",
        meaning="Removes an ordering check (`<`, `<=`, `>`, `>=`) and forces execution into the `if` branch.",
        how_to_kill="Add a test that should take the `else` branch and assert it does not enter the `if` branch.",
        aliases=("RemoveConditionalMutator_ORDER_IF",),
    ),
    MutatorEntry(
        short_id="REMOVE_CONDITIONALS_EQUAL_IF",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.RemoveConditionalMutator_EQUAL_IF",
        group="STRONGER",
        title="Removed equality/null check (if branch forced)",
        meaning="Removes an equality/null check (`==`, `!=`) and forces execution into the `if` branch.",
        how_to_kill="Add a test where the equality condition is false and assert the `else` outcome.",
        aliases=("RemoveConditionalMutator_EQUAL_IF",),
    ),
    MutatorEntry(
        short_id="EXPERIMENTAL_SWITCH",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.experimental.SwitchMutator",
        group="STRONGER",
        title="Switch branch swap",
        meaning="Replaces `switch` case labels with the default label (or swaps first case with default).",
        how_to_kill="Test every `switch` case and the `default` branch, asserting distinct outputs.",
        aliases=("SwitchMutator",),
    ),
    # ---- Additional PIT Gregor mutators (OLD_DEFAULTS / ALL) ----
    MutatorEntry(
        short_id="NEGATE_CONDITIONALS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.NegateConditionalsMutator",
        group="ALL",
        title="Negated conditional",
        meaning="Flips a conditional check (`==` <-> `!=`, `<` <-> `>=`, `>` <-> `<=`).",
        how_to_kill="Write tests for both true and false outcomes and assert distinct results.",
        aliases=("NegateConditionalsMutator",),
    ),
    MutatorEntry(
        short_id="INLINE_CONSTS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.InlineConstantMutator",
        group="ALL",
        title="Inline constant changed",
        meaning="Alters an inline numeric/boolean constant (`0` -> `1`, `1` -> `0`, `x` -> `x+1`).",
        how_to_kill="Assert exact output values that depend directly on the constant.",
        aliases=("InlineConstantMutator",),
    ),
    MutatorEntry(
        short_id="CONSTRUCTOR_CALLS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.ConstructorCallMutator",
        group="ALL",
        title="Constructor call replaced with null",
        meaning="Replaces a `new ClassName(...)` call with `null`.",
        how_to_kill="Assert fields or behaviour of the constructed object.",
        aliases=("ConstructorCallMutator",),
    ),
    MutatorEntry(
        short_id="NON_VOID_METHOD_CALLS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.NonVoidMethodCallMutator",
        group="ALL",
        title="Non-void method call removed",
        meaning="Deletes a non-void method call and substitutes a default value (`0`/`null`/`false`).",
        how_to_kill="Assert the value derived from that call or verify the call happened.",
        aliases=("NonVoidMethodCallMutator",),
    ),
    MutatorEntry(
        short_id="REMOVE_INCREMENTS",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.experimental.RemoveIncrementsMutator",
        group="ALL",
        title="Increment removed",
        meaning="Removes a local variable increment/decrement (`i++` / `i--`).",
        how_to_kill="Assert loop counts or values updated across iterations.",
        aliases=("RemoveIncrementsMutator",),
    ),
    MutatorEntry(
        short_id="EXPERIMENTAL_ARGUMENT_PROPAGATION",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.experimental.ArgumentPropagationMutator",
        group="ALL",
        title="Argument propagation",
        meaning="Replaces a method call with one of its matching-type arguments.",
        how_to_kill="Assert that the transformation changed the input argument into a distinct result.",
        aliases=("ArgumentPropagationMutator",),
    ),
    MutatorEntry(
        short_id="EXPERIMENTAL_MEMBER_VARIABLE",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.experimental.MemberVariableMutator",
        group="ALL",
        title="Member variable assignment removed",
        meaning="Removes an assignment to a field (`this.x = ...`).",
        how_to_kill="Assert the persisted field state via getters or subsequent calls.",
        aliases=("MemberVariableMutator",),
    ),
    MutatorEntry(
        short_id="EXPERIMENTAL_NAKED_RECEIVER",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.experimental.NakedReceiverMutator",
        group="ALL",
        title="Naked receiver",
        meaning="Replaces a method call `obj.fn(...)` with `obj` itself when return type matches.",
        how_to_kill="Assert the modified return object differs from the unmutated receiver.",
        aliases=("NakedReceiverMutator",),
    ),
    MutatorEntry(
        short_id="EXPERIMENTAL_BIG_DECIMAL",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.experimental.BigDecimalMutator",
        group="ALL",
        title="BigDecimal method mutated",
        meaning="Swaps `BigDecimal` operations (e.g. `add` <-> `subtract`, `multiply` <-> `divide`).",
        how_to_kill="Assert exact `BigDecimal` outputs with `isEqualByComparingTo`.",
        aliases=("BigDecimalMutator",),
    ),
    MutatorEntry(
        short_id="EXPERIMENTAL_BIG_INTEGER",
        report_class="org.pitest.mutationtest.engine.gregor.mutators.experimental.BigIntegerMutator",
        group="ALL",
        title="BigInteger method mutated",
        meaning="Swaps `BigInteger` arithmetic/bitwise operations.",
        how_to_kill="Assert exact `BigInteger` outputs.",
        aliases=("BigIntegerMutator",),
    ),
    # ---- Descartes extreme mutators (verified in methods.json, descartes 1.3.4) ----
    MutatorEntry(
        short_id="DESCARTES_VOID",
        report_class="void",
        group="DESCARTES",
        title="Body emptied (void)",
        meaning="Replaced the entire void method body with an empty `return;` — no test noticed.",
        how_to_kill="Assert the side effect (`verify(...)` or state inspection) produced by this method.",
        aliases=("void",),
    ),
    MutatorEntry(
        short_id="DESCARTES_NULL",
        report_class="null",
        group="DESCARTES",
        title="Body replaced with return null",
        meaning="Replaced the entire method body with `return null;` — no test failed.",
        how_to_kill="Assert the actual non-null computed return value.",
        aliases=("null",),
    ),
    MutatorEntry(
        short_id="DESCARTES_EMPTY",
        report_class="empty",
        group="DESCARTES",
        title="Body replaced with empty container/array",
        meaning="Replaced the method body with returning an empty collection/array.",
        how_to_kill="Assert the populated elements in the returned collection/array.",
        aliases=("empty",),
    ),
    MutatorEntry(
        short_id="DESCARTES_TRUE",
        report_class="true",
        group="DESCARTES",
        title="Body replaced with return true",
        meaning="Replaced the boolean method body with `return true;`.",
        how_to_kill="Add a test case that expects `false` and assert it.",
        aliases=("true",),
    ),
    MutatorEntry(
        short_id="DESCARTES_FALSE",
        report_class="false",
        group="DESCARTES",
        title="Body replaced with return false",
        meaning="Replaced the boolean method body with `return false;`.",
        how_to_kill="Add a test case that expects `true` and assert it.",
        aliases=("false",),
    ),
    MutatorEntry(
        short_id="DESCARTES_CONSTANT",
        report_class="constant",
        group="DESCARTES",
        title="Body replaced with constant return",
        meaning="Replaced the method body with returning a constant (`0`, `1`, `0L`, `1L`, `0.0`, `1.0`, `'A'`, `\"\"`, `\"A\"`, etc.).",
        how_to_kill="Test at least two inputs producing distinct outputs and assert their exact values.",
        aliases=(
            "0", "1", "(short)0", "(short)1", "(byte)0", "(byte)1",
            "0L", "1L", "0.0", "1.0", "0.0f", "1.0f", "'\\40'", "'A'", '""', '"A"',
        ),
    ),
)

_BY_NAME: dict[str, MutatorEntry] = {}
for _entry in MUTATOR_CATALOGUE:
    _BY_NAME[_entry.report_class] = _entry
    _BY_NAME[_entry.short_id] = _entry
    for _al in _entry.aliases:
        _BY_NAME[_al] = _entry


def lookup_mutator(name: str) -> Optional[MutatorEntry]:
    """Find a catalogue entry by full PIT class name, short name, or Descartes operator."""
    cleaned = (name or "").strip()
    if not cleaned:
        return None
    if cleaned in _BY_NAME:
        return _BY_NAME[cleaned]
    short = cleaned.rsplit(".", 1)[-1]
    return _BY_NAME.get(short)


_COMPARE_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_.]*(?:\([^()]*\))?)\s*(>=|<=|>|<|==|!=)\s*([A-Za-z0-9_.\"]+)")
_CALL_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*\([^;{}]*\))")
_OP_FLIP = {">=": ">", ">": ">=", "<=": "<", "<": "<="}


def describe_mutant(
    mutator_name: str, report_desc: str = "", source_line: str = "", ordinal: int = 0, siblings: int = 1
) -> tuple[str, str]:
    """Return `(plain_meaning, test_idea)` tailored to the mutator and source line."""
    entry = lookup_mutator(mutator_name)
    code = (source_line or "").strip()

    if entry and entry.short_id == "CONDITIONALS_BOUNDARY" and code:
        # Handle `x.compareTo(new BigDecimal("100")) >= 0` cleanly as well as `weightKg > 5`
        ct = re.search(r"([A-Za-z_][A-Za-z0-9_.]*)\s*\.\s*compareTo\s*\((.+)\)\s*(>=|<=|>|<)\s*0\b", code)
        if ct:
            lhs, rhs, op = ct.group(1), ct.group(2).strip(), ct.group(3)
            flipped = _OP_FLIP.get(op, op)
            return (
                f"changed `{lhs} {op} {rhs}` to `{lhs} {flipped} {rhs}` — exact boundary is not checked",
                f"Test exact boundary `{rhs}` and values immediately below/above it.",
            )
        m = _COMPARE_RE.search(code)
        if m:
            lhs, op, rhs = m.group(1), m.group(2), m.group(3)
            flipped = _OP_FLIP.get(op, op)
            return (
                f"changed `{lhs} {op} {rhs}` to `{lhs} {flipped} {rhs}` — exact boundary is not checked",
                f"Test exact boundary `{rhs}` and values immediately below/above it.",
            )
    if entry and entry.short_id in ("VOID_METHOD_CALLS", "DESCARTES_VOID") and code:
        cm = _CALL_RE.search(code)
        if cm:
            return (
                f"removed call to `{cm.group(1)}` — no test noticed",
                f"Verify the side effect (`verify(...).{cm.group(1).split('.', 1)[-1]}` or assert state change).",
            )
    if entry and entry.short_id.startswith("REMOVE_CONDITIONALS_") and code:
        forced = "true (the `if` branch always runs)" if entry.short_id.endswith("_IF") else "false (the `else` branch always runs)"
        cond_m = re.search(r"\b(?:if|while)\s*\((.*)\)\s*\{?\s*$", code) or re.search(r"=\s*(.+?)\s*\?", code)
        parts = [c.strip() for c in re.split(r"&&|\|\|", cond_m.group(1))] if cond_m else []
        if siblings > 1 and len(parts) == siblings and 0 <= ordinal < len(parts):
            return f"forced `{parts[ordinal]}` to {forced}", entry.how_to_kill
        if len(parts) == 1:
            return f"forced `{parts[0]}` to {forced}", entry.how_to_kill
        return (
            f"{entry.title.lower()} at `{code[:70]}`" + (f" (condition {ordinal + 1} of {siblings})" if siblings > 1 else ""),
            entry.how_to_kill,
        )
    if entry and entry.short_id == "NULL_RETURNS":
        return (
            "replaced non-null return value with `null` — assert the computed value, not just non-null",
            entry.how_to_kill,
        )
    if entry and entry.short_id == "MATH" and code:
        return (
            f"{report_desc or entry.meaning} in `{code[:70]}`",
            entry.how_to_kill,
        )

    if entry:
        desc_part = report_desc.strip() if report_desc and report_desc.strip() != entry.title.lower() else entry.meaning
        return desc_part, entry.how_to_kill

    short = (mutator_name or "").rsplit(".", 1)[-1]
    return (report_desc or f"mutated by {short}", "Add assertions verifying the exact behaviour at this line.")


def render_mutators_markdown() -> str:
    """Render the mutator catalogue as Markdown for `testgap://mutators`."""
    lines = [
        "# PIT & Descartes Mutator Catalogue",
        "",
        "Plain-language guide to every documented PIT `DEFAULTS`, `STRONGER`, `ALL`, and Descartes mutator.",
        "",
    ]
    for grp in ("DEFAULTS", "STRONGER", "ALL", "DESCARTES"):
        items = [e for e in MUTATOR_CATALOGUE if e.group == grp]
        if not items:
            continue
        lines.append(f"## {grp} ({len(items)})")
        lines.append("")
        for e in items:
            lines.append(f"### `{e.short_id}` — {e.title}")
            lines.append(f"- **Report identifier:** `{e.report_class}`")
            lines.append(f"- **Meaning:** {e.meaning}")
            lines.append(f"- **How to kill:** {e.how_to_kill}")
            lines.append("")
    return "\n".join(lines)
