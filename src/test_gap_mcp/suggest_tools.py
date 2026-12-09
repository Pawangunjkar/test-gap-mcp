"""
Test suggestion MCP tool: `testgap_suggest_tests`.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import anyio
from mcp.types import ToolAnnotations

from test_gap_mcp.hints import call
from test_gap_mcp.safety import _guarded, resolve_allowed
from test_gap_mcp.suggest import generate_test_suggestions

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP
    from test_gap_mcp.context import GapContext

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


def register_suggest_tools(mcp: "FastMCP", ctx: "GapContext") -> None:
    """Register the test-suggestion MCP tool."""

    # ============================================================
    # CATEGORY 3: Test Suggestions (1 tool)
    # ============================================================

    @mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)
    @_guarded
    async def testgap_suggest_tests(
        repo_path: str,
        class_name: str,
        method: str = "",
        mutations: str = "",
    ) -> str:
        """Suggest concrete JUnit test methods (as text, never writing files) in the project's own style to kill surviving mutants.

        Args:
            repo_path: Repository folder inside TESTGAP_ALLOWED_ROOTS.
            class_name: Target class (e.g. `com.acme.pricing.PriceCalculator`).
            method: Optional method name to focus suggestions on.
            mutations: Optional explicit `mutations.xml` path.
        """
        def _work() -> str:
            mut_arg = str(resolve_allowed(mutations, ctx.settings.allowed_roots)) if mutations.strip() else ""
            plan = generate_test_suggestions(
                repo_path,
                class_name,
                ctx,
                method=method,
                mutations=mut_arg,
            )

            fw = plan.stack.primary_framework.upper()
            asrt = plan.stack.primary_assertion
            libs = ", ".join(plan.stack.libraries)
            style_str = f"{fw} + {asrt}" + (f" + {libs}" if libs else "")
            where_label = "existing test file" if plan.test_file_exists else "proposed new test file"

            out = [
                f"🛠️ Test suggestions — {plan.class_fqcn}" + (f".{method}" if method.strip() else ""),
                f"  • Where ({where_label}): {plan.test_file_path}",
                f"  • Style detected: {style_str}",
                f"  • Arrange source: {plan.arrange.source_label}",
                "  • Note: Suggested code is text only — this server never modifies test files.",
            ]
            for n in plan.notes:
                out.append(f"  {n}")

            if not plan.suggestions:
                out.append("\n✅ No surviving mutants found for that class/method.")
            else:
                for idx, s in enumerate(plan.suggestions, start=1):
                    out.append(f"\n### {idx}. `{s.test_name}` (targets `{s.target_method}`)")
                    out.append("Kills:")
                    for ks in s.kills_summary:
                        out.append(f"  • {ks}")
                    out.append("```java")
                    out.append(s.code)
                    out.append("```")

            out.append("\nVerify after adding these tests:")
            out.append(
                "  "
                + call(
                    "testgap_run_mutations",
                    repo_path=str(plan.repo_root),
                    target_classes=plan.class_fqcn,
                    target_tests=plan.test_class_fqcn,
                )
            )
            out.append("\nNext")
            out.append(
                "  1. "
                + call(
                    "testgap_run_mutations",
                    repo_path=str(plan.repo_root),
                    target_classes=plan.class_fqcn,
                    target_tests=plan.test_class_fqcn,
                )
                + " — confirm the new tests kill the targeted mutants"
            )
            if method.strip():
                out.append(
                    "  2. "
                    + call(
                        "testgap_method",
                        repo_path=str(plan.repo_root),
                        class_name=plan.class_fqcn,
                        method=method.strip(),
                    )
                    + " — inspect line-by-line coverage and mutants"
                )
            return "\n".join(out)

        return await anyio.to_thread.run_sync(_work)
