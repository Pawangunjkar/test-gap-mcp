"""
Live MCP stdio smoke test for test-gap-mcp.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def _text_of(res) -> str:
    return "\n".join(c.text for c in res.content if getattr(c, "type", None) == "text")


async def run_smoke(phase: str = "full") -> None:
    root = Path(__file__).resolve().parents[1]
    work_dir = tempfile.mkdtemp(prefix="testgap-smoke-work-")
    report_dir = tempfile.mkdtemp(prefix="testgap-smoke-reports-")
    env = os.environ.copy()
    env.update(
        {
            "PYTHONIOENCODING": "utf-8",
            "TESTGAP_ALLOWED_ROOTS": str(root),
            "TESTGAP_WORK_DIR": work_dir,
            "TESTGAP_REPORT_DIR": report_dir,
        }
    )

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "test_gap_mcp"],
        env=env,
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools_res = await session.list_tools()
            tool_names = [t.name for t in tools_res.tools]
            assert "testgap_check_environment" in tool_names, f"Missing testgap_check_environment in {tool_names}"

            env_res = await session.call_tool("testgap_check_environment", {})
            env_txt = _text_of(env_res)
            assert "test-gap-mcp" in env_txt, env_txt

            if phase == "phase1":
                assert len(tool_names) == 1, f"Phase 1 expected 1 tool, got {len(tool_names)}: {tool_names}"
                print(f"SMOKE OK (phase1, {len(tool_names)} tool)")
                return

            assert len(tool_names) == 15, f"Expected 15 tools, got {len(tool_names)}: {tool_names}"

            prompts_res = await session.list_prompts()
            prompt_names = {p.name for p in prompts_res.prompts}
            assert len(prompt_names) == 4, f"Expected 4 prompts, got {prompt_names}"

            mut_res = await session.call_tool(
                "testgap_read_mutations",
                {"path": str(root / "tests" / "fixtures" / "real" / "pricing-mutations-defaults-matrix.xml")},
            )
            mut_txt = _text_of(mut_res)
            assert "PriceCalculator" in mut_txt, mut_txt

            sample_repo = root / "tests" / "fixtures" / "projects" / "shop-pricing"
            gaps_res = await session.call_tool("testgap_find_gaps", {"repo_path": str(sample_repo)})
            gaps_txt = _text_of(gaps_res)
            assert "PriceCalculator" in gaps_txt, gaps_txt

            sug_res = await session.call_tool(
                "testgap_suggest_tests",
                {
                    "repo_path": str(sample_repo),
                    "class_name": "com.acme.pricing.PriceCalculator",
                    "method": "applyDiscount",
                },
            )
            sug_txt = _text_of(sug_res)
            assert "applyDiscount" in sug_txt, sug_txt

            res = await session.read_resource("testgap://mutators")
            res_txt = "\n".join(getattr(c, "text", "") for c in res.contents)
            assert "CONDITIONALS_BOUNDARY" in res_txt, "Missing CONDITIONALS_BOUNDARY in testgap://mutators"

            print(f"SMOKE OK ({len(tool_names)} tools, {len(prompt_names)} prompts, mutators OK)")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "full"
    asyncio.run(run_smoke(mode))
