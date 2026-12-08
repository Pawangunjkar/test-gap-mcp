"""
Repository structure inspection: Maven/Gradle modules, source/test roots,
and test framework / assertion library stack detection.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from test_gap_mcp.build_files import PomInfo, find_gradle_subprojects, find_repo_poms
from test_gap_mcp.safety import resolve_allowed

if TYPE_CHECKING:
    from test_gap_mcp.context import GapContext


@dataclass(frozen=True)
class TestStack:
    """Detected test runner and assertion/mocking libraries for a module or repo."""

    frameworks: tuple[str, ...] = ()  # "junit5", "junit4", "testng"
    assertions: tuple[str, ...] = ()  # "assertj", "hamcrest", "junit", "truth"
    libraries: tuple[str, ...] = ()   # "mockito", "spring-test", "restassured", "reactor-test"

    @property
    def primary_framework(self) -> str:
        for fw in ("junit5", "junit4", "testng"):
            if fw in self.frameworks:
                return fw
        return "junit5"

    @property
    def primary_assertion(self) -> str:
        for lib in ("assertj", "hamcrest", "truth", "junit"):
            if lib in self.assertions:
                return lib
        return "junit"


@dataclass
class ModuleInfo:
    name: str
    root: Path
    rel_path: str  # "." for single-module root
    build_tool: str  # "maven" | "gradle" | "unknown"
    main_roots: tuple[Path, ...]
    test_roots: tuple[Path, ...]
    test_stack: TestStack
    pom: PomInfo | None = None
    argline_warning: str = ""


@dataclass
class ProjectStructure:
    repo_root: Path
    build_tool: str
    modules: list[ModuleInfo] = field(default_factory=list)


_IMPORT_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("framework", "junit5", re.compile(r"org\.junit\.jupiter\.")),
    ("framework", "junit4", re.compile(r"import\s+(?:static\s+)?org\.junit\.(?:Test|Assert|Before|After|Rule)\b")),
    ("framework", "testng", re.compile(r"org\.testng\.")),
    ("assertion", "assertj", re.compile(r"org\.assertj\.core\.api\.")),
    ("assertion", "hamcrest", re.compile(r"org\.hamcrest\.")),
    ("assertion", "truth", re.compile(r"com\.google\.common\.truth\.")),
    ("assertion", "junit", re.compile(r"org\.junit\.(?:jupiter\.api\.Assertions|Assert)\b")),
    ("library", "mockito", re.compile(r"org\.mockito\.")),
    ("library", "spring-test", re.compile(r"(?:@WebMvcTest|org\.springframework\.test\.|MockMvc|WebTestClient)")),
    ("library", "restassured", re.compile(r"io\.restassured\.")),
    ("library", "reactor-test", re.compile(r"reactor\.test\.StepVerifier")),
)


def _detect_test_stack(mod_root: Path, test_roots: tuple[Path, ...], pom: PomInfo | None) -> TestStack:
    fws: list[str] = []
    asserts: list[str] = []
    libs: list[str] = []

    def _add(bucket: list[str], val: str) -> None:
        if val not in bucket:
            bucket.append(val)

    if pom is not None:
        for dg, da, _, _ in pom.deps:
            coord = f"{dg}:{da}".lower()
            if "junit-jupiter" in coord:
                _add(fws, "junit5")
            elif coord == "junit:junit":
                _add(fws, "junit4")
            elif "testng" in coord:
                _add(fws, "testng")
            if "assertj" in coord:
                _add(asserts, "assertj")
            elif "hamcrest" in coord:
                _add(asserts, "hamcrest")
            elif "truth" in coord:
                _add(asserts, "truth")
            if "mockito" in coord:
                _add(libs, "mockito")
            elif "spring-boot-starter-test" in coord or "spring-test" in coord:
                _add(libs, "spring-test")
            elif "rest-assured" in coord:
                _add(libs, "restassured")
            elif "reactor-test" in coord:
                _add(libs, "reactor-test")

    for troot in test_roots:
        if not troot.is_dir():
            continue
        for src in sorted(troot.rglob("*")):
            if src.suffix.lower() not in (".java", ".kt"):
                continue
            try:
                head = src.read_text(encoding="utf-8", errors="replace")[:8192]
            except OSError:
                continue
            for kind, tag, pat in _IMPORT_PATTERNS:
                if pat.search(head):
                    if kind == "framework":
                        _add(fws, tag)
                    elif kind == "assertion":
                        _add(asserts, tag)
                    else:
                        _add(libs, tag)

    # Check Gradle build file if present
    for gname in ("build.gradle", "build.gradle.kts"):
        gp = mod_root / gname
        if gp.is_file():
            gtext = gp.read_text(encoding="utf-8", errors="replace")
            if "junit-jupiter" in gtext or "useJUnitPlatform" in gtext:
                _add(fws, "junit5")
            elif "junit:junit" in gtext:
                _add(fws, "junit4")
            if "assertj" in gtext:
                _add(asserts, "assertj")
            if "hamcrest" in gtext:
                _add(asserts, "hamcrest")
            if "mockito" in gtext:
                _add(libs, "mockito")

    if fws and not asserts:
        _add(asserts, "junit")

    return TestStack(frameworks=tuple(fws), assertions=tuple(asserts), libraries=tuple(libs))


def _check_surefire_argline_warning(pom: PomInfo | None) -> str:
    """Detect `<argLine>` in surefire configuration that omits `@{argLine}` / `${argLine}`."""
    if pom is None:
        return ""
    for pg, pa, _, pel in pom.plugins:
        if pa in ("maven-surefire-plugin", "maven-failsafe-plugin"):
            for el in pel.iter():
                tag = el.tag.split("}", 1)[-1]
                if tag == "argLine":
                    val = (el.text or "").strip()
                    if val and "@{argLine}" not in val and "${argLine}" not in val:
                        return (
                            f"{pom.path.name} ({pa}) sets <argLine>{val}</argLine> without "
                            "@{argLine} or ${argLine}; JaCoCo prepare-agent will not attach."
                        )
    return ""


def _source_roots_for(mod_root: Path) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    main_cands = [mod_root / "src" / "main" / "java", mod_root / "src" / "main" / "kotlin"]
    test_cands = [mod_root / "src" / "test" / "java", mod_root / "src" / "test" / "kotlin"]
    mains = tuple(p for p in main_cands if p.is_dir())
    tests = tuple(p for p in test_cands if p.is_dir())
    return mains, tests


def inspect_project(repo_path: str | Path, ctx: "GapContext") -> ProjectStructure:
    """Discover Maven or Gradle modules, source/test roots, and test stack."""
    repo_root = resolve_allowed(repo_path, ctx.settings.allowed_roots)
    poms = find_repo_poms(repo_root, ctx)

    if poms:
        modules: list[ModuleInfo] = []
        for pom in poms:
            mod_root = pom.path.parent
            mains, tests = _source_roots_for(mod_root)
            if pom.packaging == "pom" and pom.modules and not mains and not tests:
                continue
            rel = mod_root.relative_to(repo_root).as_posix()
            name = pom.artifact_id or (mod_root.name if rel != "." else repo_root.name)
            stack = _detect_test_stack(mod_root, tests, pom)
            arg_warn = _check_surefire_argline_warning(pom)
            modules.append(
                ModuleInfo(
                    name=name,
                    root=mod_root,
                    rel_path=rel,
                    build_tool="maven",
                    main_roots=mains,
                    test_roots=tests,
                    test_stack=stack,
                    pom=pom,
                    argline_warning=arg_warn,
                )
            )
        if not modules:
            # Parent-only repo fallback
            mains, tests = _source_roots_for(repo_root)
            modules.append(
                ModuleInfo(
                    name=poms[0].artifact_id or repo_root.name,
                    root=repo_root,
                    rel_path=".",
                    build_tool="maven",
                    main_roots=mains,
                    test_roots=tests,
                    test_stack=_detect_test_stack(repo_root, tests, poms[0]),
                    pom=poms[0],
                    argline_warning=_check_surefire_argline_warning(poms[0]),
                )
            )
        return ProjectStructure(repo_root=repo_root, build_tool="maven", modules=modules)

    # Gradle detection
    gradle_subs = find_gradle_subprojects(repo_root)
    is_gradle = bool(gradle_subs) or (repo_root / "build.gradle").is_file() or (repo_root / "build.gradle.kts").is_file()
    if is_gradle:
        mod_roots = gradle_subs or [repo_root]
        modules = []
        for mr in mod_roots:
            mains, tests = _source_roots_for(mr)
            rel = mr.relative_to(repo_root).as_posix()
            modules.append(
                ModuleInfo(
                    name=mr.name if rel != "." else repo_root.name,
                    root=mr,
                    rel_path=rel,
                    build_tool="gradle",
                    main_roots=mains,
                    test_roots=tests,
                    test_stack=_detect_test_stack(mr, tests, None),
                )
            )
        return ProjectStructure(repo_root=repo_root, build_tool="gradle", modules=modules)

    mains, tests = _source_roots_for(repo_root)
    return ProjectStructure(
        repo_root=repo_root,
        build_tool="unknown",
        modules=[
            ModuleInfo(
                name=repo_root.name,
                root=repo_root,
                rel_path=".",
                build_tool="unknown",
                main_roots=mains,
                test_roots=tests,
                test_stack=_detect_test_stack(repo_root, tests, None),
            )
        ],
    )
