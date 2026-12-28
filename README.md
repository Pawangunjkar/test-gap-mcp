# 🎯 Test Gap MCP Server (`test-gap-mcp`)

> **Coverage tells you what your tests run; mutation testing tells you what they check.**

A Python **Model Context Protocol (MCP)** server that combines **JaCoCo coverage**, **PIT / Descartes mutation testing**, **Surefire / Failsafe test reports**, and **static test-source scanning** to find Java methods whose tests execute the code without verifying its results — then ranks the riskiest gaps, explains each surviving mutant in plain English, and proposes concrete JUnit test methods in your project's own style.

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![MCP Protocol](https://img.shields.io/badge/protocol-MCP-green.svg)](https://modelcontextprotocol.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Need help with a Spring Boot application?** I do upgrades and small fixes at a fixed price: [see what I offer](https://payhip.com/pgdevtools/spring-boot-upgrades).

---

## 🛡️ Safety Model (Read This First)

- **Your repository is never modified:** All analysis tools are strictly read-only. Suggested test methods are returned as text — this server **never writes or edits `.java` test files**.
- **Maven runs only on an isolated copy (opt-in):** `testgap_run_coverage` and `testgap_run_mutations` are disabled by default (`TESTGAP_ALLOW_BUILD=false`). When enabled, the server copies the repository to `TESTGAP_WORK_DIR/<job-id>/repo` (skipping `.git`, `target`, `build`, `.idea`, `node_modules`, `.gradle`, preserving `.mvn/wrapper`, refusing symlink/junction escapes and repos over 50,000 files or 2 GB), runs Maven there, and deletes older marked copies beyond `TESTGAP_KEEP_WORKCOPIES`.
- **What may be downloaded when Maven runs:** Maven downloads `org.jacoco:jacoco-maven-plugin:0.8.16`, `org.pitest:pitest-maven:1.30.2`, `org.pitest:pitest-junit5-plugin:1.2.3` (for JUnit 5 projects), and optionally `eu.stamp-project:descartes:1.3.4` (for `engine="descartes"`) into `~/.m2/repository` on the first run unless `TESTGAP_MAVEN_OFFLINE=true`.
- **Path guard, XML entity guard, hardened git & redaction:** Paths are locked inside `TESTGAP_ALLOWED_ROOTS`, XML reports containing `<!ENTITY` declarations are rejected, git runs strictly read-only (`core.fsmonitor=false`, empty `core.hooksPath`, `--no-ext-diff`, `--no-textconv`), and every output passes through centralized secret redaction and a 40 KB cap.

---

## 📋 Requirements

- **Python 3.10+** and [`uv`](https://docs.astral.sh/uv/) (or `pip`).
- **Reading reports** (JaCoCo XML, PIT `mutations.xml`, Descartes `methods.json`, Surefire XML) and scanning test sources need nothing else.
- **`testgap_run_coverage` / `testgap_run_mutations`** need **Maven 3.6+**, a JDK that can build the project, and `TESTGAP_ALLOW_BUILD=true`.
  Maven is started with `TESTGAP_JAVA_HOME` when set; otherwise with `JAVA_HOME`, unless `JAVA_HOME` is missing or older than Java 11, in which case the JDK of the `java` on `PATH` is used and the job output says so.
- **`testgap_diff`** and churn-weighted ranking need `git` on `PATH`.
- `testgap_check_environment` shows which `java`, Maven JDK, `mvn` and `git` will be used.

---

## 📥 Installation & Client Configuration

This package is not on PyPI. Install it straight from GitHub.

### Run with `uvx` (recommended)

```bash
uvx --from git+https://github.com/Pawangunjkar/test-gap-mcp test-gap-mcp
```

**Windows says "An Application Control policy has blocked this file"?** Smart App Control blocks the small `.exe` that
`uvx` creates. Start the server through Python instead:

```bash
uvx --from git+https://github.com/Pawangunjkar/test-gap-mcp python -m test_gap_mcp
```

In a JSON config, use `"args": ["--from", "git+https://github.com/Pawangunjkar/test-gap-mcp", "python", "-m", "test_gap_mcp"]`.

### Or install with `pip`

```bash
pip install git+https://github.com/Pawangunjkar/test-gap-mcp
test-gap-mcp
```

### Claude Code

```bash
claude mcp add test-gap -e TESTGAP_ALLOWED_ROOTS=C:/src/my-java-repos -e TESTGAP_ALLOW_BUILD=false -- uvx --from git+https://github.com/Pawangunjkar/test-gap-mcp test-gap-mcp
```

### Claude Desktop / Cursor / Antigravity (`mcpServers` JSON)

```json
{
  "mcpServers": {
    "test-gap": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/Pawangunjkar/test-gap-mcp", "test-gap-mcp"],
      "env": {
        "TESTGAP_ALLOWED_ROOTS": "C:/src/my-java-repos",
        "TESTGAP_ALLOW_BUILD": "false"
      }
    }
  }
}
```

> On Windows, separate path lists (`*_ALLOWED_ROOTS`) with `;`; on macOS/Linux use `:`. The server speaks stdio by default; set `HOST`/`PORT` (and a token for non-loopback hosts) to serve Streamable HTTP instead.

---

## 📊 Getting Reports

You can either generate JaCoCo and PIT reports in your build already, or let this server run them on a copy with `TESTGAP_ALLOW_BUILD=true`.

### Option A: Let `test-gap-mcp` run them on a copy

1. Set `TESTGAP_ALLOW_BUILD=true`.
2. Call `testgap_run_coverage(repo_path=...)` and poll `testgap_job_status(job_id=...)`.
3. Call `testgap_run_mutations(repo_path=..., target_classes='com.acme.pricing.*')` and poll `testgap_job_status(job_id=...)`.

### Option B: Generate reports in Maven (`pom.xml`)

```xml
<plugin>
    <groupId>org.jacoco</groupId>
    <artifactId>jacoco-maven-plugin</artifactId>
    <version>0.8.16</version>
    <executions>
        <execution>
            <goals>
                <goal>prepare-agent</goal>
            </goals>
        </execution>
        <execution>
            <id>report</id>
            <phase>test</phase>
            <goals>
                <goal>report</goal>
            </goals>
        </execution>
    </executions>
</plugin>

<plugin>
    <groupId>org.pitest</groupId>
    <artifactId>pitest-maven</artifactId>
    <version>1.30.2</version>
    <configuration>
        <targetClasses>
            <param>com.acme.*</param>
        </targetClasses>
        <outputFormats>
            <value>XML</value>
            <value>HTML</value>
        </outputFormats>
        <timestampedReports>false</timestampedReports>
        <fullMutationMatrix>true</fullMutationMatrix>
    </configuration>
    <dependencies>
        <!-- Required for JUnit 5 -->
        <dependency>
            <groupId>org.pitest</groupId>
            <artifactId>pitest-junit5-plugin</artifactId>
            <version>1.2.3</version>
        </dependency>
        <!-- Optional: Descartes extreme-mutation engine (<mutationEngine>descartes</mutationEngine>) -->
        <dependency>
            <groupId>eu.stamp-project</groupId>
            <artifactId>descartes</artifactId>
            <version>1.3.4</version>
        </dependency>
    </dependencies>
</plugin>
```

> **Surefire `argLine` note:** If your `maven-surefire-plugin` configures `<argLine>`, include `@{argLine}` (e.g. `<argLine>-Xmx512m @{argLine}</argLine>`) and define an empty `<argLine/>` property so JaCoCo's agent attaches during `test`.

### Option C: Generate reports in Gradle (`build.gradle` / `build.gradle.kts`)

```groovy
plugins {
    id 'jacoco'
    id 'info.solidsoft.pitest' version '1.19.0'
}

jacocoTestReport {
    reports {
        xml.required = true
    }
}

pitest {
    junit5PluginVersion = '1.2.3'
    outputFormats = ['XML', 'HTML']
    timestampedReports = false
    fullMutationMatrix = true
}
```

Run `./gradlew test jacocoTestReport pitest`, then point `testgap_find_gaps` at the project folder (Gradle reports are read-only; this server never launches Gradle).

---

## 🛠 Tools (15 tools + 1 resource + 4 prompts)

### Environment (1 tool)
- `testgap_check_environment`: Check server/Python/MCP versions, `java`/`JAVA_HOME`/`mvn`/`git`, `TESTGAP_ALLOW_BUILD`, cached `~/.m2` plugins, allowed roots, and `TESTGAP_WORK_DIR` disk space.

### Report Readers (3 tools)
- `testgap_read_coverage`: Read JaCoCo XML per module, package, and class, plus the worst 15 methods by CRAP score.
- `testgap_read_mutations`: Read PIT `mutations.xml` and/or Descartes `methods.json`, showing mutation score, test strength, survivors by mutator, and the status legend.
- `testgap_read_tests`: Read Surefire/Failsafe or Gradle `TEST-*.xml` summaries (totals, slowest 10 tests, failures grouped by exception, skipped/flaky, and red-suite warning).

### Gap Analysis & Diff Mode (5 tools + `testgap://mutators` resource)
- `testgap_find_gaps`: Discover newest reports per module (never double-counting aggregate + module reports), flag stale reports, classify **G1–G4** gaps, exclude trivial accessors/`equals`/`hashCode`/`toString`/`@Generated`, and rank by risk (`kind × log-complexity × unchecked_fraction × 90d_churn × visibility`).
- `testgap_uncovered`: List risky under-covered methods (**G3**: line coverage < 50% and complexity >= `min_complexity` or CRAP >= 30).
- `testgap_scan_tests`: Scan test files statically for **G4** test smells (no assertions, `isNotNull()`-only, `assertTrue(true)`, swallowed exceptions, `@Disabled`/`@Ignore`, `Thread.sleep`) without false positives across JUnit 4/5, AssertJ, Hamcrest, Truth, Mockito, Spring MockMvc/WebTestClient, RestAssured, StepVerifier, Awaitility, ExpectedException, and helper methods.
- `testgap_method`: Deep dive on one method showing annotated source lines (`✔` covered, `◐` partial branch, `✘` missed), surviving mutants in plain words, and tests that ran it (kill matrix or static fallback). Supports overload disambiguation.
- `testgap_diff`: Scope changed-line coverage, mutants on changed lines, and gaps strictly to `.java` hunks between `base_ref` and `head_ref` via `git merge-base` + `git diff --unified=0`.
- `testgap://mutators`: Markdown reference resource covering all 31 documented PIT `DEFAULTS`, `STRONGER`, `ALL`, and Descartes operators.

### Test Suggestions (1 tool)
- `testgap_suggest_tests`: Propose concrete JUnit test methods as text in the module's detected style (JUnit 4/5, AssertJ/Hamcrest/JUnit, Mockito `verify`), copying existing arrange code with line citations, deriving boundary inputs (`99.99`/`100`/`100.01`), using `isEqualByComparingTo` for `BigDecimal`, and marking expected values with `/* FILL IN: ... */` instead of guessing.

### Run & Jobs (4 tools)
- `testgap_run_coverage`: Opt-in background JaCoCo run on a copy of the repo (with Surefire `argLine` pitfall check).
- `testgap_run_mutations`: Opt-in background PIT (`gregor` or `descartes`) run on a copy of the repo (`target_classes` required; `*` refused unless `all=True`; minimal byte-preserving `pom.xml` injection in the copy).
- `testgap_job_status`: Check job status, workcopy `pom.xml` diff, parsed coverage/mutation summary, failing-suite details, and log tail.
- `testgap_cancel_job`: Cancel a queued or running job and kill its entire subprocess tree.

### Report (1 tool)
- `testgap_report`: Render (and optionally save under `TESTGAP_REPORT_DIR`) a redacted Markdown report comparing coverage vs. test strength, top 10 gaps with suggested tests, test smells, and measurement metadata.

### Prompts (4)
- `testgap_find_weak_tests` — find covered-but-unchecked methods and generate tests
- `testgap_before_merge` — check a branch's changed lines with `testgap_diff` before merging
- `testgap_improve_class` — harden one class and verify mutants are killed
- `testgap_first_run` — first-time setup when no reports exist yet

---

## ⚙️ Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `TESTGAP_ALLOWED_ROOTS` | Current working directory | `os.pathsep`-separated folders (`;` Windows, `:` POSIX) the server may read |
| `TESTGAP_WORK_DIR` | `~/.test-gap-mcp/work` | Repository copies, job logs, internal cache, and run reports |
| `TESTGAP_ALLOW_BUILD` | `false` | Permit running Maven (`coverage` and `mutations`) on an isolated copy |
| `TESTGAP_MAVEN_OFFLINE` | `false` | Pass `-o` to Maven once JaCoCo/PIT artifacts are cached |
| `TESTGAP_JAVA_HOME` | Unset | JDK used to run Maven; when unset, `JAVA_HOME` is used unless it is missing or older than Java 11 (then the `java` on `PATH`) |
| `TESTGAP_MAVEN_ARGS` | Empty | Validated extra Maven flags (e.g. `-s settings.xml -P ci`) |
| `TESTGAP_JACOCO_VERSION` | `0.8.16` | `org.jacoco:jacoco-maven-plugin` version |
| `TESTGAP_PIT_VERSION` | `1.30.2` | `org.pitest:pitest-maven` version |
| `TESTGAP_PIT_JUNIT5_VERSION` | `1.2.3` | `org.pitest:pitest-junit5-plugin` version (injected in copy for JUnit 5) |
| `TESTGAP_DESCARTES_VERSION` | `1.3.4` | `eu.stamp-project:descartes` version (used with `engine="descartes"`) |
| `TESTGAP_BUILD_TIMEOUT` | `3600` | Seconds per Maven job |
| `TESTGAP_MAX_JOBS` | `1` | Concurrent Maven jobs |
| `TESTGAP_KEEP_WORKCOPIES` | `5` | Number of recent marked workcopies kept before cleanup |
| `TESTGAP_EXCLUDE_TRIVIAL` | `true` | Exclude getters/setters, `equals`/`hashCode`/`toString`, record accessors, `@Generated`, and default ctors from gap rankings |
| `TESTGAP_MIN_MUTANTS` | `2` | Minimum covered mutants before PIT-inferred G1 classification |
| `TESTGAP_REPORT_DIR` | `~/.test-gap-mcp/reports` | Output folder for `testgap_report(save=True)` |
| `HOST` / `PORT` / `TESTGAP_HTTP_TOKEN` | `127.0.0.1` / `8000` / empty | Streamable-HTTP mode settings; non-loopback `HOST` refuses to bind without `TESTGAP_HTTP_TOKEN` |

---

## 📖 Worked Example (Real Output on `shop-pricing`)

`tests/fixtures/projects/shop-pricing` is a two-module Maven sample. With `TESTGAP_ALLOW_BUILD=true`, `testgap_run_coverage` and `testgap_run_mutations(target_classes='com.acme.pricing.*')` produced real JaCoCo and PIT reports on a copy; then `testgap_find_gaps(repo_path=...)` ranks the gaps:

```text
🎯 Test gaps — shop-pricing (2 modules)
📈 Lines run by tests 57%   🧬 Mutants detected among covered code (test strength) 52%

Ranked gaps                                           kind    cov  mutants  survived   risk
  1 PriceCalculator.applyDiscount(BigDecimal, Cust…   G1     100%        5         5   12.0
      ran by PriceCalculatorTest.calculatesPrice — passed with every mutant (only asserts isNotNull() / assertNotNull())
      not checked: line 10: changed `total >= new BigDecimal("100")` to `total > new BigDecimal("100")` — exact boundary is not checked; line 10: forced `total.compareTo(new BigDecimal("100")) >= 0` to false (the `else` branch always runs); line 13: forced `customer != null` to false (the `else` branch always runs); +2 more surviving
      factors: kind=3 × (1+log2(1+cx=4)) × unchecked=1.00 × churn=1.0 × vis=1.2
  2 AuditService.record(Order)                        G1     100%        2         2    9.3
      ran by AuditServiceTest.recordsOrder — passed with every mutant
      not checked: line 11: forced `order != null` to false (the `else` branch always runs); line 12: removed call to `auditLog.write("ORDER:" + order.getId())` — no test noticed
  3 TaxTable.rateFor(String, int, boolean)            G3       0%        —         —    8.5  CRAP 156
  4 ShippingRules.cost(String, int, boolean)          G2      75%        7         4    4.9
```

`testgap_method(repo_path=..., class_name='com.acme.pricing.PriceCalculator', method='applyDiscount')` shows each surviving mutant on its source line:

```text
  ◐   10 |         if (total.compareTo(new BigDecimal("100")) >= 0) {
         [⚠️ SURVIVED] changed `total >= new BigDecimal("100")` to `total > new BigDecimal("100")` — exact boundary is not checked
         [⚠️ SURVIVED] forced `total.compareTo(new BigDecimal("100")) >= 0` to false (the `else` branch always runs)
  ✔   11 |             rate = new BigDecimal("0.10");
  ◐   13 |         if (customer != null && customer.vip()) {
         [⚠️ SURVIVED] forced `customer != null` to false (the `else` branch always runs)
         [⚠️ SURVIVED] forced `customer.vip()` to false (the `else` branch always runs)
```

`testgap_suggest_tests` then writes boundary tests in the module's own style (JUnit 5 + AssertJ here), with the expected values left as `/* FILL IN */` because only the business rule knows them:

```java
    @Test
    void applyDiscountChecksBoundaryAt100() {
        // Arrange (from PriceCalculatorTest.java:11)
        PriceCalculator calculator = new PriceCalculator();

        BigDecimal resultBelow = calculator.applyDiscount(new BigDecimal("99.99"), /* FILL IN: Customer arg2 */ null);
        BigDecimal expectedBelow = /* FILL IN: expected BigDecimal for new BigDecimal("99.99") */;
        assertThat(resultBelow).isEqualByComparingTo(expectedBelow);
        BigDecimal resultAtBoundary = calculator.applyDiscount(new BigDecimal("100"), /* FILL IN: Customer arg2 */ null);
        ...
    }
```

After adding the tests, re-run PIT on just that class (`testgap_run_mutations(target_classes='com.acme.pricing.PriceCalculator', target_tests='com.acme.pricing.PriceCalculatorTest')`). The narrow run only replaces that class's results: `testgap_find_gaps` keeps the other classes from the earlier full run.

---

## 🧪 Development

```bash
git clone https://github.com/Pawangunjkar/test-gap-mcp
cd test-gap-mcp
uv sync --extra dev          # or: python -m venv .venv && pip install -e ".[dev]"
uv run pytest -q
```

The tests that run real Maven, JaCoCo and PIT jobs on `shop-pricing` are skipped unless you set `TESTGAP_IT_MAVEN=1` (they need Maven, a JDK 11+, and network access or a warm `~/.m2`; add `TESTGAP_MAVEN_OFFLINE=true` once cached). `scripts/capture_real_reports.py` regenerates the real report fixtures in `tests/fixtures/real/`.

`scripts/smoke_stdio.py` starts the server over stdio the way an MCP client does, lists its tools and calls a few of them on the sample fixtures.

---

## 🤝 Works with `java-incident-triage-mcp` and `java-upgrade-planner-mcp`

- **After an incident (`java-incident-triage-mcp`):** Once `triage_incident` identifies the root-cause method, run `testgap_method` and `testgap_suggest_tests` on that class/method to verify whether existing tests actually check its failure mode and add a regression test.
- **Before a Java/framework upgrade (`java-upgrade-planner-mcp`):** Run `testgap_find_gaps` first to harden covered-but-unchecked hotspots before upgrading JDK or dependency versions.

---

## ⚠️ Limitations

- **Gradle reports are read-only:** Gradle projects are indexed and their JaCoCo/PIT/Surefire reports are parsed, but this server never runs Gradle daemons.
- **Mutation testing is slow on large codebases:** PIT runs the test suite repeatedly per mutant. Always narrow `target_classes` (and `target_tests` when validating one class) rather than mutating an entire repository at once.
- **Equivalent mutants exist and cannot be killed:** Some valid mutations produce identical observable behaviour regardless of input (for example, changing `<=` to `<` on an unreachable equality case, or mutating a cache/optimisation branch that yields the same final output). When every possible assertion would still pass, the survivor is equivalent — inspect the line with `testgap_method` and ignore or refactor rather than chasing 100% synthetic score.
- **Kotlin is best effort:** Source indexing and JaCoCo/PIT report parsing work for Kotlin classes and facades, while static test scanning and Java test suggestions target Java syntax.

---

## 📄 License

MIT — see [LICENSE](LICENSE).
