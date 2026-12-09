"""
Maven command builders, minimal workcopy `pom.xml` injection for PIT/Descartes,
rough mutant-count estimation, and console log/result parsers.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import difflib
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from test_gap_mcp.build_files import PomInfo, load_pom
from test_gap_mcp.discover import discover_reports
from test_gap_mcp.jacoco import parse_jacoco_xml
from test_gap_mcp.jobs import JobRecord, SubprocessSpec
from test_gap_mcp.pit import parse_descartes_json, parse_pit_xml
from test_gap_mcp.project import ModuleInfo, ProjectStructure, inspect_project
from test_gap_mcp.safety import (
    SafetyError,
    resolve_maven_executable,
    validate_maven_args,
)
from test_gap_mcp.surefire import parse_surefire_files

if TYPE_CHECKING:
    from test_gap_mcp.context import GapContext

_TARGET_CLASS_RE = re.compile(r"^[A-Za-z0-9_$.*,?\s-]+$")
_MUTATOR_GROUP_RE = re.compile(r"^[A-Za-z0-9_,]+$")
_MODULE_NAME_RE = re.compile(r"^[A-Za-z0-9_.:/-]+$")
_PIT_GEN_RE = re.compile(r"Generated\s+(\d+)\s+mutations\s+Killed\s+(\d+)\s*\((\d+)%\)")
_PIT_STRENGTH_RE = re.compile(r"Mutations with no coverage\s+(\d+)\.\s*Test strength\s+(\d+)%")
_PIT_FAIL_DESC_RE = re.compile(r"Description\s*\[testClass=([^,\]]+),\s*name=([^\]]+)\]")


def validate_target_expr(raw: str, label: str = "target_classes") -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        raise SafetyError(f"❌ `{label}` is required (e.g. 'com.acme.pricing.*').")
    if not _TARGET_CLASS_RE.fullmatch(cleaned):
        raise SafetyError(f"❌ Invalid `{label}` pattern: {cleaned!r}")
    return cleaned


def validate_module_arg(module: str) -> str:
    cleaned = (module or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("-") or not _MODULE_NAME_RE.fullmatch(cleaned):
        raise SafetyError(f"❌ Invalid module name: {cleaned!r}")
    return cleaned


def estimate_mutant_count(repo_root: Path, ctx: "GapContext", module: str = "") -> tuple[int, str]:
    """Rough mutant estimate (~2 per covered line from JaCoCo, or ~2 per 3 non-blank Java lines)."""
    disc = discover_reports(repo_root, ctx, module_filter=module)
    covered_lines = 0
    for mr in disc.modules:
        if mr.jacoco is not None:
            try:
                jrep = parse_jacoco_xml(mr.jacoco.path)
                lc = jrep.totals.get("LINE")
                if lc:
                    covered_lines += lc.covered
            except Exception:
                pass
    if covered_lines > 0:
        return covered_lines * 2, f"rough guess from JaCoCo ({covered_lines} covered lines × ~2)"

    src_lines = 0
    for mr in disc.modules:
        for r in mr.module.main_roots:
            if r.is_dir():
                for jf in r.rglob("*.java"):
                    try:
                        src_lines += sum(1 for ln in jf.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip())
                    except OSError:
                        pass
    est = max(10, (src_lines * 2) // 3)
    return est, f"rough guess from source size ({src_lines} non-blank Java lines)"


def _select_target_modules(proj: ProjectStructure, module: str) -> list[ModuleInfo]:
    if not module.strip():
        return list(proj.modules)
    mf = module.strip().lower()
    matched = [m for m in proj.modules if m.name.lower() == mf or m.rel_path.lower() == mf]
    if not matched:
        avail = ", ".join(m.name for m in proj.modules)
        raise SafetyError(f"❌ Unknown module {module!r}. Available modules: {avail}")
    return matched


def _base_maven_cmd(workcopy_root: Path, ctx: "GapContext") -> list[str]:
    mvn_exe = resolve_maven_executable(workcopy_root, allow_mvnw=True)
    if not mvn_exe:
        raise SafetyError("❌ Neither mvnw nor mvn/mvn.cmd was found on PATH.")
    cmd = [mvn_exe, "-B", "--no-transfer-progress", "-Dstyle.color=never"]
    if ctx.settings.maven_offline:
        cmd.append("-o")
    cmd.extend(validate_maven_args(ctx.settings.maven_args))
    return cmd


def _java_major(java_exe: Path) -> int:
    """Major version of a `java` executable (8 for 1.8.0_x), or 0 when it cannot be run."""
    try:
        proc = subprocess.run(
            [str(java_exe), "-version"], capture_output=True, text=True, timeout=15,
            stdin=subprocess.DEVNULL, errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return 0
    m = re.search(r'version "(\d+)(?:\.(\d+))?', (proc.stderr or "") + (proc.stdout or ""))
    if not m:
        return 0
    major = int(m.group(1))
    return int(m.group(2) or 0) if major == 1 else major


def _path_java_home() -> Optional[Path]:
    """The JDK home of the `java` on PATH (follows Windows javapath links via java.home)."""
    java = shutil.which("java")
    if not java:
        return None
    try:
        proc = subprocess.run(
            [java, "-XshowSettings:properties", "-version"], capture_output=True, text=True, timeout=15,
            stdin=subprocess.DEVNULL, errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"^\s*java\.home = (.+)$", (proc.stderr or "") + "\n" + (proc.stdout or ""), re.MULTILINE)
    return Path(m.group(1).strip()) if m else None


def resolve_maven_java_home(ctx: "GapContext") -> tuple[str, str]:
    """(JAVA_HOME for Maven or "" to keep the user's, a note saying which JDK Maven runs on and why)."""
    exe = "java.exe" if os.name == "nt" else "java"
    if ctx.settings.java_home:
        return ctx.settings.java_home, f"ℹ️ Maven runs on {ctx.settings.java_home} (TESTGAP_JAVA_HOME)."
    current = os.environ.get("JAVA_HOME", "").strip()
    path_home = _path_java_home()
    if path_home is None or not (path_home / "bin" / exe).is_file():
        return "", ""
    path_v = _java_major(path_home / "bin" / exe)
    if not current:
        return str(path_home), f"ℹ️ Maven runs on JDK {path_v} ({path_home}, the java on PATH; JAVA_HOME is unset)."
    cur_v = _java_major(Path(current) / "bin" / exe)
    if path_v > cur_v:
        return str(path_home), (
            f"ℹ️ Maven runs on JDK {path_v} ({path_home}, the java on PATH) instead of JAVA_HOME's JDK {cur_v or '?'}. "
            "Set TESTGAP_JAVA_HOME to choose the JDK."
        )
    return "", ""


def _maven_env(ctx: "GapContext") -> tuple[dict[str, str], list[str]]:
    env = {"MAVEN_OPTS": "-Duser.language=en -Duser.country=US"}
    home, note = resolve_maven_java_home(ctx)
    if home:
        env["JAVA_HOME"] = home
    return env, ([note] if note else [])


def prepare_coverage_spec(
    workcopy_root: Path,
    ctx: "GapContext",
    module: str = "",
) -> SubprocessSpec:
    """Build Maven command + preflight argLine warnings for JaCoCo coverage in `workcopy_root`."""
    mod_clean = validate_module_arg(module)
    proj = inspect_project(workcopy_root, ctx)
    targets = _select_target_modules(proj, mod_clean)
    warnings = [m.argline_warning for m in targets if m.argline_warning]

    jac_v = ctx.settings.jacoco_version
    cmd = _base_maven_cmd(workcopy_root, ctx)
    cmd.extend([
        f"org.jacoco:jacoco-maven-plugin:{jac_v}:prepare-agent",
        "test",
        f"org.jacoco:jacoco-maven-plugin:{jac_v}:report",
    ])
    if mod_clean:
        cmd.extend(["-pl", mod_clean, "-am"])

    maven_env, jdk_notes = _maven_env(ctx)
    return SubprocessSpec(
        command=cmd,
        cwd=workcopy_root,
        env=maven_env,
        timeout=ctx.settings.build_timeout,
        warnings=jdk_notes + warnings,
    )


def summarize_coverage_job(workcopy_root: Path, rec: JobRecord, ctx: "GapContext", module: str = "") -> dict[str, Any]:
    """Inspect JaCoCo XML and Surefire XML produced inside `workcopy_root`."""
    proj = inspect_project(workcopy_root, ctx)
    targets = _select_target_modules(proj, module)
    reports: list[dict[str, Any]] = []
    warnings = list(rec.warnings)
    sf_files: list[Path] = []

    for m in targets:
        j_path = m.root / "target" / "site" / "jacoco" / "jacoco.xml"
        if not j_path.is_file():
            warnings.append(f"{m.name}: jacoco.xml was not generated ({j_path}).")
        elif j_path.stat().st_size == 0:
            warnings.append(f"{m.name}: jacoco.xml is empty (0 bytes) — check surefire argLine / tests.")
        else:
            jrep = parse_jacoco_xml(j_path)
            lc = jrep.totals.get("LINE")
            bc = jrep.totals.get("BRANCH")
            if lc is None or lc.total == 0:
                warnings.append(f"{m.name}: jacoco.xml contains 0 instrumented lines (empty report).")
            else:
                reports.append({
                    "module": m.name,
                    "path": str(j_path),
                    "lines_covered": lc.covered,
                    "lines_total": lc.total,
                    "line_pct": round(lc.pct, 1),
                    "branches_covered": bc.covered if bc else 0,
                    "branches_total": bc.total if bc else 0,
                })
        sf_dir = m.root / "target" / "surefire-reports"
        if sf_dir.is_dir():
            sf_files.extend(sorted(sf_dir.glob("TEST-*.xml")))

    sf_summary = parse_surefire_files(sf_files) if sf_files else None
    return {
        "reports": reports,
        "warnings": warnings,
        "surefire": {
            "total": sf_summary.total,
            "passed": sf_summary.passed,
            "failures": sf_summary.failures,
            "errors": sf_summary.errors,
            "skipped": sf_summary.skipped,
            "is_green": sf_summary.is_green,
        } if sf_summary else None,
    }


def inject_pit_into_workcopy_pom(
    pom_path: Path,
    ctx: "GapContext",
    *,
    uses_junit5: bool,
    engine: str,
) -> str:
    """Minimally inject `org.pitest:pitest-maven` into a workcopy `pom.xml` and return a unified diff."""
    original = pom_path.read_bytes().decode("utf-8", errors="replace")
    nl = "\r\n" if "\r\n" in original else "\n"
    info: Optional[PomInfo] = load_pom(pom_path)
    has_pit = bool(info and any(pa == "pitest-maven" for _, pa, _, _ in info.plugins))
    if has_pit:
        return ""

    deps: list[str] = []
    if uses_junit5:
        deps.append(
            f"                    <dependency>{nl}"
            f"                        <groupId>org.pitest</groupId>{nl}"
            f"                        <artifactId>pitest-junit5-plugin</artifactId>{nl}"
            f"                        <version>{ctx.settings.pit_junit5_version}</version>{nl}"
            f"                    </dependency>"
        )
    if engine == "descartes":
        deps.append(
            f"                    <dependency>{nl}"
            f"                        <groupId>eu.stamp-project</groupId>{nl}"
            f"                        <artifactId>descartes</artifactId>{nl}"
            f"                        <version>{ctx.settings.descartes_version}</version>{nl}"
            f"                    </dependency>"
        )

    deps_xml = ""
    if deps:
        deps_xml = f"{nl}                <dependencies>{nl}" + nl.join(deps) + f"{nl}                </dependencies>"

    # `<parseSurefireConfig>false</parseSurefireConfig>` avoids PIT 1.30.2 crashing on Surefire's `@{argLine}`
    cfg_items = [f"                    <parseSurefireConfig>false</parseSurefireConfig>"]
    if engine == "descartes":
        cfg_items.append("                    <mutationEngine>descartes</mutationEngine>")
    cfg_xml = f"{nl}                <configuration>{nl}" + nl.join(cfg_items) + f"{nl}                </configuration>"

    plugin_xml = (
        f"            <plugin>{nl}"
        f"                <groupId>org.pitest</groupId>{nl}"
        f"                <artifactId>pitest-maven</artifactId>{nl}"
        f"                <version>{ctx.settings.pit_version}</version>"
        f"{cfg_xml}{deps_xml}{nl}"
        f"            </plugin>"
    )

    if "</plugins>" in original:
        # Insert directly before the last </plugins> inside <build> (avoiding <pluginManagement>)
        # Find </plugins> not immediately followed by </pluginManagement> if possible
        idx = original.rfind("</plugins>")
        pm_idx = original.rfind("</pluginManagement>")
        if pm_idx != -1 and idx < pm_idx:
            # Only <pluginManagement> has </plugins>; append <plugins>...</plugins> inside <build>
            updated = original.replace(
                "</build>",
                f"        <plugins>{nl}{plugin_xml}{nl}        </plugins>{nl}    </build>",
                1,
            )
        else:
            line_start = original.rfind("\n", 0, idx)
            updated = original[: line_start + 1] + plugin_xml + nl + original[line_start + 1 :]
    elif "</build>" in original:
        updated = original.replace(
            "</build>",
            f"        <plugins>{nl}{plugin_xml}{nl}        </plugins>{nl}    </build>",
            1,
        )
    elif "</project>" in original:
        updated = original.replace(
            "</project>",
            f"    <build>{nl}        <plugins>{nl}{plugin_xml}{nl}        </plugins>{nl}    </build>{nl}</project>",
            1,
        )
    else:
        raise SafetyError(f"❌ Could not find </plugins>, </build>, or </project> in {pom_path}")

    pom_path.write_bytes(updated.encode("utf-8"))
    diff = difflib.unified_diff(
        original.splitlines(),
        updated.splitlines(),
        fromfile=f"{pom_path.name} (original)",
        tofile=f"{pom_path.name} (workcopy)",
        lineterm="",
    )
    return "\n".join(diff)


def prepare_mutations_spec(
    workcopy_root: Path,
    ctx: "GapContext",
    *,
    target_classes: str,
    target_tests: str = "",
    module: str = "",
    engine: str = "gregor",
    mutators: str = "DEFAULTS",
) -> tuple[SubprocessSpec, str]:
    """Inject PIT into workcopy `pom.xml` (if absent) and build the PIT Maven command."""
    eng = (engine or "gregor").strip().lower()
    if eng not in ("gregor", "descartes"):
        raise SafetyError(f"❌ Unknown engine {engine!r}. Use 'gregor' or 'descartes'.")

    tc = validate_target_expr(target_classes, "target_classes")
    tt = validate_target_expr(target_tests, "target_tests") if target_tests.strip() else ""
    mod_clean = validate_module_arg(module)
    mut_group = (mutators or "DEFAULTS").strip()
    if not _MUTATOR_GROUP_RE.fullmatch(mut_group):
        raise SafetyError(f"❌ Invalid mutators parameter: {mut_group!r}")

    proj = inspect_project(workcopy_root, ctx)
    targets = _select_target_modules(proj, mod_clean)
    uses_j5 = any("junit5" in m.test_stack.frameworks for m in targets)

    diffs: list[str] = []
    for m in targets:
        if m.pom is not None and m.pom.path.is_file():
            d = inject_pit_into_workcopy_pom(m.pom.path, ctx, uses_junit5=uses_j5, engine=eng)
            if d:
                diffs.append(d)
    pom_diff = "\n".join(diffs)

    threads = max(1, (os.cpu_count() or 2) - 1)
    out_formats = "XML,METHODS" if eng == "descartes" else "XML,HTML"
    cmd = _base_maven_cmd(workcopy_root, ctx)
    cmd.extend([
        "test-compile",
        f"org.pitest:pitest-maven:{ctx.settings.pit_version}:mutationCoverage",
        f"-DtargetClasses={tc}",
        f"-DoutputFormats={out_formats}",
        "-DtimestampedReports=false",
        "-DfullMutationMatrix=true",
        f"-Dthreads={threads}",
    ])
    if tt:
        cmd.append(f"-DtargetTests={tt}")
    if eng == "gregor":
        cmd.append(f"-Dmutators={mut_group}")
    if mod_clean:
        cmd.extend(["-pl", mod_clean])

    maven_env, jdk_notes = _maven_env(ctx)
    spec = SubprocessSpec(
        command=cmd,
        cwd=workcopy_root,
        env=maven_env,
        timeout=ctx.settings.build_timeout,
        warnings=jdk_notes,
    )
    return spec, pom_diff


def parse_pit_console_summary(log_text: str) -> dict[str, Any]:
    """Parse PIT console statistics and red-suite failure info from Maven log text."""
    out: dict[str, Any] = {}
    gm = _PIT_GEN_RE.search(log_text)
    if gm:
        out["generated"] = int(gm.group(1))
        out["killed"] = int(gm.group(2))
        out["mutation_score_pct"] = int(gm.group(3))
    sm = _PIT_STRENGTH_RE.search(log_text)
    if sm:
        out["no_coverage"] = int(sm.group(1))
        out["test_strength_pct"] = int(sm.group(2))
    if "Mutation testing requires a green suite" in log_text or "did not pass without mutation" in log_text:
        out["red_suite"] = True
        failing = [f"{m.group(1)} ({m.group(2)})" for m in _PIT_FAIL_DESC_RE.finditer(log_text)]
        out["failing_tests_from_log"] = failing
    return out


def summarize_mutations_job(
    workcopy_root: Path,
    rec: JobRecord,
    ctx: "GapContext",
    *,
    module: str = "",
    pom_diff: str = "",
) -> dict[str, Any]:
    """Parse PIT XML, Descartes JSON, console log, and Surefire failures after a mutation job."""
    log_text = Path(rec.log_path).read_text(encoding="utf-8", errors="replace") if Path(rec.log_path).is_file() else ""
    console = parse_pit_console_summary(log_text)

    proj = inspect_project(workcopy_root, ctx)
    targets = _select_target_modules(proj, module)
    report_paths: list[str] = []
    class_scores: list[dict[str, Any]] = []
    descartes_pseudo: list[str] = []
    sf_files: list[Path] = []

    for m in targets:
        mut_xml = m.root / "target" / "pit-reports" / "mutations.xml"
        if mut_xml.is_file():
            report_paths.append(str(mut_xml))
            prep = parse_pit_xml(mut_xml)
            for cls, cs in sorted(prep.by_class.items()):
                class_scores.append({
                    "module": m.name,
                    "class": cls,
                    "total": cs.total,
                    "detected": cs.detected,
                    "survived": cs.survived,
                    "no_coverage": cs.no_coverage,
                    "mutation_score_pct": round(cs.mutation_score_pct, 1),
                    "test_strength_pct": round(cs.test_strength_pct, 1),
                })
        desc_json = m.root / "target" / "pit-reports" / "methods.json"
        if desc_json.is_file():
            report_paths.append(str(desc_json))
            drep = parse_descartes_json(desc_json)
            for dm in drep.pseudo_tested:
                descartes_pseudo.append(dm.display_signature)
        sf_dir = m.root / "target" / "surefire-reports"
        if sf_dir.is_dir():
            sf_files.extend(sorted(sf_dir.glob("TEST-*.xml")))

    sf_failures: list[str] = []
    if sf_files:
        sf = parse_surefire_files(sf_files)
        for _etype, items in sf.failing_by_type.items():
            for c in items:
                sf_failures.append(f"{c.classname}.{c.name}: {c.message}")

    return {
        "console": console,
        "report_paths": report_paths,
        "class_scores": class_scores,
        "descartes_pseudo_tested": descartes_pseudo,
        "surefire_failures": sf_failures,
        "pom_diff": pom_diff,
    }
