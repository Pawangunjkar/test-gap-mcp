"""
Next-step call hints, pluralization, and table column clipping.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
Ported from java-incident-triage-mcp.
"""

from __future__ import annotations

from typing import Any, Optional

_HINTS = {
    "repo_path": "<git repo folder>",
    "path": "<report file or folder>",
    "class_name": "<fully qualified class name>",
    "method": "<method name>",
    "coverage": "<jacoco.xml path>",
    "mutations": "<mutations.xml path>",
    "target_classes": "<class glob e.g. com.acme.*>",
    "target_tests": "<test class glob>",
    "base_ref": "<base branch or commit>",
    "head_ref": "<head branch or commit>",
    "module": "<Maven module name>",
    "job_id": "<job id>",
}

_OPTIONAL = {"coverage", "mutations", "target_tests", "module", "head_ref", "method"}


def call(tool: str, **args: Any) -> str:
    """`tool(a='known', b=<hint>)`: None or '' renders the argument's hint; unknown optional args are omitted."""
    parts = []
    for key, value in args.items():
        if (value is None or value == "") and key in _OPTIONAL:
            continue
        if value is None or value == "":
            parts.append(f"{key}={_HINTS.get(key, f'<{key}>')}")
        else:
            parts.append(f"{key}={value!r}")
    return f"{tool}({', '.join(parts)})"


def evidence_ref(source: str) -> Optional[str]:
    """The path to repeat in a later call, or None when it was inline text."""
    return None if not source or source == "text" else source


def plural(count: int, word: str, plural_word: str = "") -> str:
    return f"{count} {word if count == 1 else (plural_word or word + 's')}"


def clip(text: str, width: int) -> str:
    """Cut text to a table column, marking the cut with an ellipsis."""
    if width <= 1:
        return text[:width]
    return text if len(text) <= width else text[: width - 1] + "…"
