# Changelog

## [Unreleased]

### Security
- HTTP mode on localhost rejects requests for foreign host names, so a web page cannot reach the server through DNS
  rebinding.

## [1.0.0] - 2026-12-09

### Fixed (review before first release)
- Maven runs on `TESTGAP_JAVA_HOME` when set; otherwise on `JAVA_HOME`, unless it is missing or older than Java 11, in which case the JDK of the `java` on `PATH` is used and the job output says so. Before, PIT 1.30 and JaCoCo 0.8.16 failed on a JDK 8 `JAVA_HOME`. `testgap_check_environment` shows the Maven JDK.
- A narrow PIT run (one class, after adding a test) no longer hides the other classes: classes missing from the newest `mutations.xml` are taken from older reports, and the report header says so.
- Two RemoveConditional mutants on one line (`a != null && b.vip()`) are now described by the condition each one forced (`customer != null`, `customer.vip()`) instead of two identical lines.
- Job warnings that already start with a status marker are no longer prefixed with a second ⚠️.

### Added
- **Environment & Safety Core:** `testgap_check_environment`, path guard (`TESTGAP_ALLOWED_ROOTS`, device/UNC/NUL/traversal rejection), XML `<!ENTITY` guard (allowing JaCoCo's entity-free `report.dtd`), hardened read-only `git` execution, centralized `@_guarded` redaction (preserving `YYYYMMDD-HHMMSS` job IDs and `.java:NN` frames) + 40 KB output clamping, isolated repository workcopies under `TESTGAP_WORK_DIR` (50k files / 2 GB caps, `.test-gap-workcopy` marker, retention cleanup), and background `JobManager` with process-tree cancellation (`taskkill /T /F` on Windows, `killpg` on POSIX), queueing, timeouts, and `lost` recovery on restart.
- **Report Readers (3 tools):** `testgap_read_coverage` (JaCoCo XML per module/package/class, line ranges, CRAP scores, descriptor formatting, inner-class/lambda roll-up), `testgap_read_mutations` (PIT `mutations.xml` with/without `fullMutationMatrix` + Descartes `methods.json`, status legend matching PIT `DetectionStatus`), and `testgap_read_tests` (Surefire/Failsafe `TEST-*.xml` totals, slowest 10, failures grouped by exception, skipped/flaky, red-suite warning).
- **Gap Analysis & Diff Mode (5 tools + `testgap://mutators`):** `testgap_find_gaps` (G1–G4 classification, Descartes authority vs PIT inference, trivial-method exclusion, 90-day git churn & public visibility scoring), `testgap_uncovered` (G3), `testgap_scan_tests` (G4 smells + zero-false-positive recognition across JUnit 4/5, AssertJ, Hamcrest, Truth, Mockito, Spring MockMvc/WebTestClient, RestAssured, Reactor StepVerifier, Awaitility, ExpectedException, and helper assertions), `testgap_method` (source with `✔`/`◐`/`✘` marks + mutants + covering tests), `testgap_diff` (`git merge-base` + `diff --unified=0`), and `testgap://mutators` (31 PIT `DEFAULTS`/`STRONGER`/`ALL` and Descartes operators verified against `pitest-1.30.2.jar` and `descartes-1.3.4`).
- **Test Suggestions (1 tool):** `testgap_suggest_tests` (style-matched JUnit 4/5 + AssertJ/Hamcrest + Mockito suggestions as text, quoted arrange snippets, derived boundary values, `isEqualByComparingTo` for `BigDecimal`, `/* FILL IN: ... */` markers instead of guessed expected values).
- **Opt-In Maven Runners & Jobs (4 tools):** `testgap_run_coverage` (with `argLine` pitfall check), `testgap_run_mutations` (Gregor & Descartes, `target_classes='*'` guard, minimal byte-preserving `pom.xml` injection in workcopy with diff, `<parseSurefireConfig>false</parseSurefireConfig>` for `@{argLine}` compatibility), `testgap_job_status`, and `testgap_cancel_job`.
- **Report & Prompts (1 tool + 4 prompts):** `testgap_report` (Markdown report with side-by-side coverage vs test strength, top 10 suggestions, and optional save under `TESTGAP_REPORT_DIR`), plus `testgap_find_weak_tests`, `testgap_before_merge`, `testgap_improve_class`, and `testgap_first_run`.
