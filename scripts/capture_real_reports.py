"""
Capture real JaCoCo, PIT (DEFAULTS, STRONGER, no-matrix), Descartes, and Surefire reports
from a temporary copy of `tests/fixtures/projects/shop-pricing/` into `tests/fixtures/real/`.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests" / "fixtures" / "projects" / "shop-pricing"
REAL_DIR = ROOT / "tests" / "fixtures" / "real"

JACOCO_VER = os.environ.get("TESTGAP_JACOCO_VERSION", "0.8.16")
PIT_VER = os.environ.get("TESTGAP_PIT_VERSION", "1.30.2")
PIT_J5_VER = os.environ.get("TESTGAP_PIT_JUNIT5_VERSION", "1.2.3")
DESCARTES_VER = os.environ.get("TESTGAP_DESCARTES_VERSION", "1.3.4")


def _find_jdk25_home() -> str:
    cand = Path(r"C:\Program Files\Java\jdk-25")
    if cand.is_dir():
        return str(cand)
    return os.environ.get("JAVA_HOME", "")


def _mvn_exe() -> str:
    exe = shutil.which("mvn.cmd") or shutil.which("mvn")
    if not exe:
        raise RuntimeError("mvn not found on PATH")
    return exe


def _run(cmd: list[str], cwd: Path, env: dict[str, str], check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout[-3000:]}\nSTDERR:\n{proc.stderr[-1500:]}"
        )
    return proc


def _inject_pit_plugin(pom_path: Path, *, junit5: bool, descartes: bool) -> None:
    text = pom_path.read_text(encoding="utf-8")
    deps = []
    if junit5:
        deps.append(
            f"""                    <dependency>
                        <groupId>org.pitest</groupId>
                        <artifactId>pitest-junit5-plugin</artifactId>
                        <version>{PIT_J5_VER}</version>
                    </dependency>"""
        )
    if descartes:
        deps.append(
            f"""                    <dependency>
                        <groupId>eu.stamp-project</groupId>
                        <artifactId>descartes</artifactId>
                        <version>{DESCARTES_VER}</version>
                    </dependency>"""
        )
    deps_block = "\n                <dependencies>\n" + "\n".join(deps) + "\n                </dependencies>" if deps else ""
    engine_line = "\n                    <mutationEngine>descartes</mutationEngine>" if descartes else ""
    plugin_block = f"""            <plugin>
                <groupId>org.pitest</groupId>
                <artifactId>pitest-maven</artifactId>
                <version>{PIT_VER}</version>
                <configuration>
                    <parseSurefireConfig>false</parseSurefireConfig>{engine_line}
                </configuration>{deps_block}
            </plugin>
        </plugins>"""
    if "</plugins>" not in text:
        raise RuntimeError(f"Expected </plugins> in {pom_path}")
    pom_path.write_text(text.replace("        </plugins>", plugin_block), encoding="utf-8")


def main() -> None:
    REAL_DIR.mkdir(parents=True, exist_ok=True)
    sf_dir = REAL_DIR / "surefire"
    sf_dir.mkdir(parents=True, exist_ok=True)

    mvn = _mvn_exe()
    env = os.environ.copy()
    jdk25 = _find_jdk25_home()
    if jdk25:
        env["JAVA_HOME"] = jdk25
    env["MAVEN_OPTS"] = "-Duser.language=en -Duser.country=US"

    tmp_base = Path(tempfile.mkdtemp(prefix="testgap-capture-"))
    readme_entries: list[str] = []
    now_utc = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    java_ver_proc = _run(["java", "-version"], cwd=tmp_base, env=env, check=False)
    java_ver_line = (java_ver_proc.stderr or java_ver_proc.stdout).strip().splitlines()[0]

    try:
        # 1. JaCoCo + Surefire on pricing (and billing Surefire)
        work1 = tmp_base / "jacoco-run"
        shutil.copytree(SAMPLE, work1)
        cmd_jacoco = [
            mvn, "-B", "--no-transfer-progress", "-Dstyle.color=never",
            f"org.jacoco:jacoco-maven-plugin:{JACOCO_VER}:prepare-agent",
            "test",
            f"org.jacoco:jacoco-maven-plugin:{JACOCO_VER}:report",
        ]
        p_jac = _run(cmd_jacoco, cwd=work1, env=env)
        (REAL_DIR / "pricing-jacoco.log").write_text(p_jac.stdout + "\n" + p_jac.stderr, encoding="utf-8")
        shutil.copy2(work1 / "pricing" / "target" / "site" / "jacoco" / "jacoco.xml", REAL_DIR / "pricing-jacoco.xml")
        for sf in (work1 / "pricing" / "target" / "surefire-reports").glob("TEST-*.xml"):
            shutil.copy2(sf, sf_dir / f"pricing-{sf.name}")
        for sf in (work1 / "billing" / "target" / "surefire-reports").glob("TEST-*.xml"):
            shutil.copy2(sf, sf_dir / f"billing-{sf.name}")
        readme_entries.append(f"- `pricing-jacoco.xml`, `pricing-jacoco.log`, `surefire/*`: `{' '.join(cmd_jacoco[1:])}`")

        # 2. PIT DEFAULTS with fullMutationMatrix=true
        work2 = tmp_base / "pit-defaults-matrix"
        shutil.copytree(SAMPLE, work2)
        _inject_pit_plugin(work2 / "pricing" / "pom.xml", junit5=True, descartes=False)
        cmd_pit_def = [
            mvn, "-B", "--no-transfer-progress", "-Dstyle.color=never",
            "test-compile", f"org.pitest:pitest-maven:{PIT_VER}:mutationCoverage",
            "-DtargetClasses=com.acme.pricing.*",
            "-Dmutators=DEFAULTS",
            "-DoutputFormats=XML,HTML",
            "-DtimestampedReports=false",
            "-DfullMutationMatrix=true",
            "-Dthreads=4",
        ]
        p_def = _run(cmd_pit_def, cwd=work2 / "pricing", env=env)
        (REAL_DIR / "pricing-pit-defaults-matrix.log").write_text(p_def.stdout + "\n" + p_def.stderr, encoding="utf-8")
        shutil.copy2(
            work2 / "pricing" / "target" / "pit-reports" / "mutations.xml",
            REAL_DIR / "pricing-mutations-defaults-matrix.xml",
        )
        readme_entries.append(f"- `pricing-mutations-defaults-matrix.xml`, `pricing-pit-defaults-matrix.log`: `{' '.join(cmd_pit_def[1:])}`")

        # 3. PIT STRONGER with fullMutationMatrix=true
        work3 = tmp_base / "pit-stronger-matrix"
        shutil.copytree(SAMPLE, work3)
        _inject_pit_plugin(work3 / "pricing" / "pom.xml", junit5=True, descartes=False)
        cmd_pit_str = [
            mvn, "-B", "--no-transfer-progress", "-Dstyle.color=never",
            "test-compile", f"org.pitest:pitest-maven:{PIT_VER}:mutationCoverage",
            "-DtargetClasses=com.acme.pricing.*",
            "-Dmutators=STRONGER",
            "-DoutputFormats=XML,HTML",
            "-DtimestampedReports=false",
            "-DfullMutationMatrix=true",
            "-Dthreads=4",
        ]
        p_str = _run(cmd_pit_str, cwd=work3 / "pricing", env=env)
        (REAL_DIR / "pricing-pit-stronger-matrix.log").write_text(p_str.stdout + "\n" + p_str.stderr, encoding="utf-8")
        shutil.copy2(
            work3 / "pricing" / "target" / "pit-reports" / "mutations.xml",
            REAL_DIR / "pricing-mutations-stronger-matrix.xml",
        )
        readme_entries.append(f"- `pricing-mutations-stronger-matrix.xml`, `pricing-pit-stronger-matrix.log`: `{' '.join(cmd_pit_str[1:])}`")

        # 4. PIT DEFAULTS without matrix (fullMutationMatrix=false)
        work4 = tmp_base / "pit-nomatrix"
        shutil.copytree(SAMPLE, work4)
        _inject_pit_plugin(work4 / "pricing" / "pom.xml", junit5=True, descartes=False)
        cmd_pit_nm = [
            mvn, "-B", "--no-transfer-progress", "-Dstyle.color=never",
            "test-compile", f"org.pitest:pitest-maven:{PIT_VER}:mutationCoverage",
            "-DtargetClasses=com.acme.pricing.*",
            "-Dmutators=DEFAULTS",
            "-DoutputFormats=XML",
            "-DtimestampedReports=false",
            "-DfullMutationMatrix=false",
            "-Dthreads=4",
        ]
        p_nm = _run(cmd_pit_nm, cwd=work4 / "pricing", env=env)
        (REAL_DIR / "pricing-pit-nomatrix.log").write_text(p_nm.stdout + "\n" + p_nm.stderr, encoding="utf-8")
        shutil.copy2(
            work4 / "pricing" / "target" / "pit-reports" / "mutations.xml",
            REAL_DIR / "pricing-mutations-nomatrix.xml",
        )
        readme_entries.append(f"- `pricing-mutations-nomatrix.xml`, `pricing-pit-nomatrix.log`: `{' '.join(cmd_pit_nm[1:])}`")

        # 5. Descartes
        work5 = tmp_base / "pit-descartes"
        shutil.copytree(SAMPLE, work5)
        _inject_pit_plugin(work5 / "pricing" / "pom.xml", junit5=True, descartes=True)
        cmd_desc = [
            mvn, "-B", "--no-transfer-progress", "-Dstyle.color=never",
            "test-compile", f"org.pitest:pitest-maven:{PIT_VER}:mutationCoverage",
            "-DtargetClasses=com.acme.pricing.*",
            "-DoutputFormats=XML,METHODS",
            "-DtimestampedReports=false",
            "-DfullMutationMatrix=true",
            "-Dthreads=4",
        ]
        p_desc = _run(cmd_desc, cwd=work5 / "pricing", env=env)
        (REAL_DIR / "pricing-descartes.log").write_text(p_desc.stdout + "\n" + p_desc.stderr, encoding="utf-8")
        shutil.copy2(
            work5 / "pricing" / "target" / "pit-reports" / "mutations.xml",
            REAL_DIR / "pricing-descartes-mutations.xml",
        )
        shutil.copy2(
            work5 / "pricing" / "target" / "pit-reports" / "methods.json",
            REAL_DIR / "pricing-descartes-methods.json",
        )
        readme_entries.append(f"- `pricing-descartes-mutations.xml`, `pricing-descartes-methods.json`, `pricing-descartes.log`: `{' '.join(cmd_desc[1:])}`")

        # 6. Failing test run (Maven + Surefire failure log + XML)
        work6 = tmp_base / "failing-run"
        shutil.copytree(SAMPLE, work6)
        failing_test = work6 / "pricing" / "src" / "test" / "java" / "com" / "acme" / "pricing" / "BrokenTest.java"
        failing_test.write_text(
            "package com.acme.pricing;\n"
            "import org.junit.jupiter.api.Test;\n"
            "import java.math.BigDecimal;\n"
            "import static org.assertj.core.api.Assertions.assertThat;\n"
            "class BrokenTest {\n"
            "    @Test void failsBoundary() {\n"
            "        PriceCalculator c = new PriceCalculator();\n"
            "        assertThat(c.applyDiscount(new BigDecimal(\"100\"), new Customer(\"x\", false)))"
            ".isEqualByComparingTo(\"100.00\");\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        p_fail = _run([mvn, "-B", "--no-transfer-progress", "-Dstyle.color=never", "test", "-pl", "pricing"], cwd=work6, env=env, check=False)
        (REAL_DIR / "mvn-failing-test.log").write_text(p_fail.stdout + "\n" + p_fail.stderr, encoding="utf-8")
        fail_xml = work6 / "pricing" / "target" / "surefire-reports" / "TEST-com.acme.pricing.BrokenTest.xml"
        if fail_xml.is_file():
            shutil.copy2(fail_xml, sf_dir / "failing-TEST-com.acme.pricing.BrokenTest.xml")
        readme_entries.append("- `mvn-failing-test.log`, `surefire/failing-TEST-com.acme.pricing.BrokenTest.xml`: `mvn -B test -pl pricing` with deliberate assertion failure")

        # 7. Failing PIT run (when suite is red)
        _inject_pit_plugin(work6 / "pricing" / "pom.xml", junit5=True, descartes=False)
        p_pit_fail = _run(
            [
                mvn, "-B", "--no-transfer-progress", "-Dstyle.color=never",
                "test-compile", f"org.pitest:pitest-maven:{PIT_VER}:mutationCoverage",
                "-DtargetClasses=com.acme.pricing.*",
            ],
            cwd=work6 / "pricing", env=env, check=False,
        )
        (REAL_DIR / "pit-failing-test.log").write_text(p_pit_fail.stdout + "\n" + p_pit_fail.stderr, encoding="utf-8")
        readme_entries.append("- `pit-failing-test.log`: PIT run aborted on red test suite (`BrokenTest`)")

        readme = "\n".join([
            "# Real Captures (`tests/fixtures/real/`)",
            "",
            f"- **Captured (UTC):** {now_utc}",
            f"- **Java:** {java_ver_line}",
            f"- **JaCoCo:** `org.jacoco:jacoco-maven-plugin:{JACOCO_VER}`",
            f"- **PIT:** `org.pitest:pitest-maven:{PIT_VER}` + `org.pitest:pitest-junit5-plugin:{PIT_J5_VER}`",
            f"- **Descartes:** `eu.stamp-project:descartes:{DESCARTES_VER}`",
            "",
            "## Files",
            *readme_entries,
            "",
        ])
        (REAL_DIR / "README.md").write_text(readme, encoding="utf-8")
        print(f"Captured real reports into {REAL_DIR}")
    finally:
        shutil.rmtree(tmp_base, ignore_errors=True)


if __name__ == "__main__":
    main()
