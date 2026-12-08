"""
Static Maven (`pom.xml`) and Gradle (`settings.gradle(.kts)`, `build.gradle(.kts)`,
`libs.versions.toml`, `gradle.lockfile`) readers.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
Ported from java-incident-triage-mcp.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from test_gap_mcp.safety import parse_xml_safe, walk_allowed

if TYPE_CHECKING:
    from test_gap_mcp.context import GapContext

try:
    import tomllib  # type: ignore[attr-defined]
except ImportError:  # Python 3.10 fallback
    tomllib = None

_PROP_RE = re.compile(r"\$\{([^}]+)\}")
_GRADLE_INCLUDE_RE = re.compile(r"""include\s*\(?\s*([^)\n]+)\)?"?"?""")
_GRADLE_STR_RE = re.compile(r"""['"]([^'"]+)['"]""")


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def child_text(el: Optional[ET.Element], name: str) -> str:
    if el is None:
        return ""
    for ch in el:
        if strip_ns(ch.tag) == name:
            return (ch.text or "").strip()
    return ""


def child_el(el: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    if el is None:
        return None
    for ch in el:
        if strip_ns(ch.tag) == name:
            return ch
    return None


def children_named(el: Optional[ET.Element], name: str) -> list[ET.Element]:
    if el is None:
        return []
    return [ch for ch in el if strip_ns(ch.tag) == name]


def resolve_props(val: str, props: dict[str, str]) -> str:
    cur = val
    for _ in range(5):
        nxt = _PROP_RE.sub(lambda m: props.get(m.group(1), m.group(0)), cur)
        if nxt == cur:
            break
        cur = nxt
    return cur


@dataclass
class PomInfo:
    path: Path
    group_id: str
    artifact_id: str
    version: str
    packaging: str
    parent_coords: tuple[str, str, str]
    props: dict[str, str]
    modules: list[str]
    deps: list[tuple[str, str, str, str]]  # g, a, v, scope
    plugins: list[tuple[str, str, str, ET.Element]]  # g, a, v, plugin_el


def load_pom(path: Path) -> Optional[PomInfo]:
    """Safely parse a `pom.xml` without expanding DTD entities."""
    try:
        root = parse_xml_safe(path, allow_entity_free_doctype=False)
    except (ET.ParseError, OSError):
        return None

    parent_el = child_el(root, "parent")
    pg = child_text(parent_el, "groupId")
    pa = child_text(parent_el, "artifactId")
    pv = child_text(parent_el, "version")

    g = child_text(root, "groupId") or pg
    a = child_text(root, "artifactId")
    v = child_text(root, "version") or pv
    packaging = child_text(root, "packaging") or "jar"

    props: dict[str, str] = {}
    if v:
        props["project.version"] = v
    if g:
        props["project.groupId"] = g
    if pv:
        props["project.parent.version"] = pv

    props_el = child_el(root, "properties")
    if props_el is not None:
        for ch in props_el:
            props[strip_ns(ch.tag)] = (ch.text or "").strip()

    modules: list[str] = []
    mods_el = child_el(root, "modules")
    for m_el in children_named(mods_el, "module"):
        m_txt = (m_el.text or "").strip()
        if m_txt:
            modules.append(m_txt)

    deps: list[tuple[str, str, str, str]] = []
    deps_el = child_el(root, "dependencies")
    for dep in children_named(deps_el, "dependency"):
        dg = child_text(dep, "groupId")
        da = child_text(dep, "artifactId")
        dv = child_text(dep, "version")
        ds = child_text(dep, "scope") or "compile"
        deps.append((dg, da, dv, ds))

    plugins: list[tuple[str, str, str, ET.Element]] = []
    plugins_el = child_el(child_el(root, "build"), "plugins")
    for pl in children_named(plugins_el, "plugin"):
        plg = child_text(pl, "groupId") or "org.apache.maven.plugins"
        pla = child_text(pl, "artifactId")
        plv = child_text(pl, "version")
        plugins.append((plg, pla, plv, pl))

    return PomInfo(
        path=path,
        group_id=g,
        artifact_id=a,
        version=v,
        packaging=packaging,
        parent_coords=(pg, pa, pv),
        props=props,
        modules=modules,
        deps=deps,
        plugins=plugins,
    )


def find_repo_poms(repo_root: Path, ctx: "GapContext") -> list[PomInfo]:
    """Load all non-build `pom.xml` files under `repo_root`."""
    all_files, _ = walk_allowed(repo_root, ctx.settings.allowed_roots, include_build_dirs=False)
    pom_paths = sorted(p for p in all_files if p.name == "pom.xml")
    poms: list[PomInfo] = []
    for pp in pom_paths:
        info = load_pom(pp)
        if info:
            poms.append(info)
    return poms


def find_gradle_subprojects(repo_root: Path) -> list[Path]:
    """Parse `settings.gradle` or `settings.gradle.kts` `include(...)` declarations statically."""
    for name in ("settings.gradle.kts", "settings.gradle"):
        sg = repo_root / name
        if not sg.is_file():
            continue
        text = sg.read_text(encoding="utf-8", errors="replace")
        dirs: list[Path] = []
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("//") or "include" not in s:
                continue
            for m in _GRADLE_STR_RE.finditer(s):
                mod_spec = m.group(1).strip()
                if not mod_spec:
                    continue
                rel = mod_spec.lstrip(":").replace(":", "/")
                cand = (repo_root / rel).resolve()
                if cand.is_dir() and cand not in dirs:
                    dirs.append(cand)
        return dirs
    return []


def parse_toml_simple(text: str) -> dict[str, Any]:
    """Minimal fallback parser for `gradle/libs.versions.toml` when running on Python 3.10."""
    if tomllib is not None:
        return tomllib.loads(text)
    data: dict[str, dict[str, Any]] = {}
    section = ""
    for raw in text.splitlines():
        s = raw.split("#", 1)[0].strip()
        if not s:
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip()
            data.setdefault(section, {})
            continue
        if "=" in s and section:
            k, v = s.split("=", 1)
            k = k.strip().strip('"').strip("'")
            v = v.strip()
            if v.startswith("{") and v.endswith("}"):
                inner: dict[str, str] = {}
                for part in v[1:-1].split(","):
                    if "=" in part:
                        ik, iv = part.split("=", 1)
                        inner[ik.strip()] = iv.strip().strip('"').strip("'")
                data[section][k] = inner
            else:
                data[section][k] = v.strip('"').strip("'")
    return data
