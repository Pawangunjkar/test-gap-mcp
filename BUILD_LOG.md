# Build Log (`test-gap-mcp`)

Continuous autonomous build log across Phases 1 → 6.

## Phase 1 — Core Scaffold, Safety, Workcopy, Jobs & Entrypoint — 2026-12-08 17:44 UTC
Gate: PASSED
Done:
- Created `test-gap-mcp` scaffold (`pyproject.toml`, `uv.lock`, `LICENSE`, `.gitignore`, `.env.example`, `README.md`, `DECISIONS.md`, `BUILD_LOG.md`).
- Implemented `context.py` (`Settings` + `GapContext` with all Section 5 `TESTGAP_*` env vars), `redact.py`, `safety.py` (path guard, XML `<!ENTITY` guard, hardened read-only git, allowlisted executables + `mvnw` build-gate, `@_guarded` redaction + 40 KB cap), `evidence.py`, `hints.py`, `source_map.py`, `git_tools.py`, and `build_files.py`.
- Implemented `workcopy.py` (safe repo copy skipping `.git`/`target`/`build`/`.idea`/`node_modules`/`.gradle`, keeping `.mvn/wrapper`, symlink/junction escape check, 50k files / 2 GB caps, `.test-gap-workcopy` marker, retention cleanup) and `jobs.py` (`JobManager` with queueing, timeout, Windows `taskkill /T /F` / POSIX `killpg` tree kill, log tailing, and `lost` marking on restart).
- Implemented `server.py` (`FastMCP("test-gap")`, `testgap_check_environment`, `/health`, loopback-guarded HTTP/Bearer + stdio) and `scripts/smoke_stdio.py`.
Tests: 7/8 passed (1 skipped: Windows `os.symlink` privilege check in `test_workcopy_rejects_symlink_escape`); stdio smoke `SMOKE OK (phase1, 1 tool)`
Real captures: none (Phase 2)
Decisions: DEC-001, DEC-002, DEC-003, DEC-004, DEC-005
Known gaps: none
Next: Phase 2 — Sample project (`shop-pricing`), JDK 25 verification of JaCoCo/PIT/Descartes, `capture_real_reports.py`, `discover.py`, `jacoco.py`, `pit.py`, `surefire.py`, and Reports tools.

## Phase 2 — Sample Project, Real Captures, Parsers & Report Tools — 2026-12-08 17:55 UTC
Gate: PASSED
Done:
- Created sample multi-module Maven project `tests/fixtures/projects/shop-pricing/` (`pricing` on JUnit 5 + AssertJ + Mockito, `billing` on JUnit 4 + Hamcrest with missing `@{argLine}` in surefire config) and `tests/helpers.py` (`make_git_repo()`).
- Verified JDK 25 compatibility of `jacoco-maven-plugin:0.8.16`, `pitest-maven:1.30.2`, `pitest-junit5-plugin:1.2.3`, `eu.stamp-project:descartes:1.3.4`, and `mockito-core:5.25.0` + `byte-buddy:1.18.17`.
- Created and executed `scripts/capture_real_reports.py`, saving real JaCoCo, PIT (`DEFAULTS` matrix, `STRONGER` matrix, no-matrix), Descartes (`methods.json` + `mutations.xml`), Surefire (`TEST-*.xml`), and failing-suite logs under `tests/fixtures/real/`.
- Implemented `project.py`, `discover.py` (newest per module, timestamped PIT dirs, aggregate fallback without double-counting, workcopy reports, staleness checks), `jacoco.py` (line ranges, CRAP, descriptors, inner/lambda roll-up), `pit.py` (PIT XML matrix/non-matrix + Descartes JSON), `surefire.py`, and `report_tools.py` (`testgap_read_coverage`, `testgap_read_mutations`, `testgap_read_tests`).
Tests: 14/15 passed (1 skipped: Windows `os.symlink` privilege check in `test_workcopy_rejects_symlink_escape`)
Real captures: `pricing-jacoco.xml`, `pricing-mutations-defaults-matrix.xml`, `pricing-mutations-stronger-matrix.xml`, `pricing-mutations-nomatrix.xml`, `pricing-descartes-mutations.xml`, `pricing-descartes-methods.json`, `surefire/*`, `mvn-failing-test.log`, `pit-failing-test.log`, `README.md` via `scripts/capture_real_reports.py`
Decisions: DEC-006, DEC-007
Known gaps: none
Next: Phase 3 — `mutators.py`, `testscan.py`, `gaps.py` (calibrated), Gaps tools (except `testgap_diff`), and `testgap://mutators` resource.

## Phase 3 — Mutators, Test Scanner, Gap Ranking & Gap Tools — 2026-12-09 14:58 UTC
Gate: PASSED
Done:
- Implemented `mutators.py` (31 entries covering all PIT `DEFAULTS`, `STRONGER`, `ALL`, and `DESCARTES` operators verified against `pitest-1.30.2.jar` and real `methods.json`, plain-language `describe_mutant()`, and `render_mutators_markdown()`).
- Implemented `testscan.py` (static test-source scanner recognizing JUnit 4/5, AssertJ, Hamcrest, Truth, Mockito, Spring MockMvc/WebTestClient, RestAssured, Reactor StepVerifier, Awaitility, `@Test(expected=...)`, `ExpectedException`, and local `assert*/verify*/check*/expect*` helpers; detects G4 smells and maps production method calls).
- Implemented `gaps.py` (G1–G4 classification, Descartes authority vs PIT inference, trivial-method exclusion, 90-day git churn & public visibility factors, calibrated risk ranking) and `gap_tools.py` (`testgap_find_gaps`, `testgap_uncovered`, `testgap_scan_tests`, `testgap_method`, `testgap://mutators` resource).
- Verified `testgap_find_gaps` live output on `shop-pricing` and tightened `compareTo` boundary descriptions, disabled-test caller exclusion, and module-scoped `target_classes` hints.
Tests: 37/38 passed (1 skipped: Windows `os.symlink` privilege check in `test_workcopy_rejects_symlink_escape`)
Real captures: verified 100% mutator coverage across all real captures from Phase 2
Decisions: DEC-008, DEC-009
Known gaps: none
Next: Phase 4 — `runners.py`, `run_tools.py`, `job_tools.py`, and `TESTGAP_IT_MAVEN=1` integration runs.

## Phase 4 — Runners, Run/Job Tools & Live Maven Integration — 2026-12-09 14:59 UTC
Gate: PASSED
Done:
- Implemented `runners.py` (JaCoCo command builder with preflight `argLine` check, minimal byte-preserving `pom.xml` PIT/Descartes injection with unified diff, Gregor & Descartes command builders, `target_classes='*'` refusal with JaCoCo-based mutant estimate, and PIT console + red-suite log parser).
- Implemented `run_tools.py` (`testgap_run_coverage`, `testgap_run_mutations` gated by `TESTGAP_ALLOW_BUILD=true`) and `job_tools.py` (`testgap_job_status`, `testgap_cancel_job`), registered in `server.py`.
- Fixed `redact.py` so `YYYYMMDD-HHMMSS` job IDs/timestamps are never falsely masked by Luhn card matching, and preserved exact LF/CRLF bytes in `inject_pit_into_workcopy_pom`.
- Removed accidentally tracked `target/` `.class` files under `shop-pricing` and added `target/` to `.gitignore`.
Tests: 42/43 passed (1 skipped: Windows `os.symlink` privilege check; live `TESTGAP_IT_MAVEN=1` coverage + mutation runs on `pricing` passed in 20.5s)
Real captures: verified `parse_pit_console_summary` on real `pricing-pit-defaults-matrix.log` and `pit-failing-test.log`
Decisions: none
Known gaps: none
Next: Phase 5 — `suggest.py`, `suggest_tools.py` (`testgap_suggest_tests`), `testgap_diff` in `gap_tools.py`, and the suggest → verify integration loop.

## Phase 5 — Test Suggestions, Diff Mode & Suggest-Verify Loop — 2026-12-09 15:03 UTC
Gate: PASSED
Done:
- Implemented `suggest.py` and `suggest_tools.py` (`testgap_suggest_tests`): detects module test framework/assertion/mocking style (JUnit 4/5, AssertJ, Hamcrest, Mockito), quotes existing arrange snippets with exact source line numbers, derives boundary inputs (`below`, `exact`, `above`), uses `isEqualByComparingTo` for `BigDecimal`, generates Mockito `verify(...)` for void side-effect mutants, never guesses expected values (`/* FILL IN: ... */`), and never modifies test files.
- Implemented `testgap_diff` in `gap_tools.py` using hardened `git merge-base` and `git diff --unified=0`, scoping JaCoCo line coverage, PIT mutants, and gaps to changed `.java` lines and checking staleness against `head_ref`.
- Registered `register_suggest_tools` in `server.py`.
- Added `tests/test_phase5.py` covering 13.5 #9, #10, and #16 (proving `0/5` -> `5/5` killed, `100.0%` test strength on `PriceCalculator` when tests addressing the suggested boundaries/branches/rounding are added to a second copy).
Tests: 45/46 passed (1 skipped: Windows `os.symlink` privilege check; live `TESTGAP_IT_MAVEN=1` suggest -> verify loop passed in 30.6s)
Real captures: verified on real `pricing-jacoco.xml` and `pricing-mutations-defaults-matrix.xml`
Decisions: none
Known gaps: none
Next: Phase 6 — `out_tools.py` (`testgap_report`), `prompts.py` (4 prompts), `README.md`, `CHANGELOG.md`, `tests/test_phase6.py`, `uv build` + wheel smoke test, and mandatory self-review.

## Phase 6 — Report Tool, Prompts, Docs, Packaging & Mandatory Self-Review — 2026-12-09 15:07 UTC
Gate: PASSED
Done:
- Implemented `out_tools.py` (`testgap_report` Markdown report with coverage vs. test strength, diff summary when run after `testgap_diff`, gaps by kind, top 10 with suggested tests, G4 test smells, measurement metadata, and optional save under `TESTGAP_REPORT_DIR`).
- Implemented `prompts.py` (4 numbered workflow prompts: `testgap_find_weak_tests`, `testgap_before_merge`, `testgap_improve_class`, `testgap_first_run`), wired into `server.py`.
- Completed `README.md` (verified Maven XML + Gradle `info.solidsoft.pitest:1.19.0` blocks, safety box, client configs, 15 tools, 4 prompts, configuration table, real worked example on `shop-pricing`, sibling-MCP integration, and limitations including equivalent mutants) and `CHANGELOG.md` (`1.0.0`).
- Added `tests/test_phase6.py` verifying exact 15 tools + 4 prompts + `testgap://mutators`, `Args:` docstrings & `ToolAnnotations` on every tool, zero placeholders in `Next` lines across all tools, and `testgap_report(save=True)`.
- Performed live stdio self-review across all tools on `shop-pricing`; improved `testgap_read_tests` repo-root inference for `Next`, `NullReturnValsMutator` / `RemoveConditionalMutator` plain-English wording in `mutators.py`, `RoundingMode` coverage in `suggest.py`, and G3 detail lines in `testgap_report`.
- Built wheel with `uv build` (`dist/test_gap_mcp-1.0.0-py3-none-any.whl` and `.tar.gz`), installed into fresh `.venv-wheel` with pinned dependencies, and passed `scripts/smoke_stdio.py full` (`SMOKE OK (15 tools, 4 prompts, mutators OK)`).

### Self-Review Checklist (Sections 6, 8, 9, 10, 11, and 12)
- **Section 6 (Safety model):** ✅ Source repository never modified (hashed before/after tools); Maven runs only when `TESTGAP_ALLOW_BUILD=true` on a `.test-gap-workcopy`-marked copy under `TESTGAP_WORK_DIR` (skipping `.git`/`target`/`build`/`.idea`/`node_modules`/`.gradle`, preserving `.mvn/wrapper`, rejecting symlink/junction escapes and >50k files / >2 GB); hardened read-only `git` (`core.fsmonitor=false`, empty `core.hooksPath`, `--no-ext-diff`, `--no-textconv`) with ref validation; path guard on `TESTGAP_ALLOWED_ROOTS`; XML `<!ENTITY` rejection; centralized `@_guarded` redaction + 40 KB cap.
- **Section 8 (Report readers):** ✅ JaCoCo XML (`jacoco.py`: line/branch/complexity, line ranges, CRAP, descriptor formatting, inner/lambda roll-up, entity-free `report.dtd` accepted); PIT `mutations.xml` (`pit.py`: all `DetectionStatus` values, `mutation_score` & `test_strength` verified to match PIT `1.30.2` console output, `fullMutationMatrix` `succeedingTests`/`killingTests`/`coveringTests` vs non-matrix fallback); Descartes `methods.json` (`pseudo-tested`/`partially-tested`/`tested`); Surefire/Failsafe `TEST-*.xml` (`surefire.py`: slowest 10, grouped failures, skipped, flaky, red-suite warning).
- **Section 9 (Gaps, ranking & diff):** ✅ G1–G4 classification, Descartes authority vs PIT inference (`TESTGAP_MIN_MUTANTS`), calibrated risk ranking (`kind × (1+log2(1+cx)) × unchecked × churn × visibility`), trivial method exclusion (`TESTGAP_EXCLUDE_TRIVIAL`), `testgap_diff` (`git merge-base` + `diff --unified=0` + `head_ref` staleness).
- **Section 10 (Mutators & suggestions):** ✅ 31-entry catalogue covering every documented PIT `DEFAULTS`/`STRONGER`/`ALL` and Descartes operator (`testgap://mutators`), verified by meta-test against all real reports; style-aware `testgap_suggest_tests` (JUnit 4/5, AssertJ/Hamcrest, `isEqualByComparingTo`, Mockito `verify`, quoted arrange lines, boundary inputs, `/* FILL IN: ... */` markers with zero guessed expected values, never writes files).
- **Section 11 (Static test scan):** ✅ Comment/string masking, zero false `no_assertion` findings across 19 assertion styles + helpers, detects `no_assertion`, `weak_only`, `always_passes`, `swallowed_exception`, `@Disabled`/`@Ignore`, and `Thread.sleep`.
- **Section 12 (Runners & jobs):** ✅ `JobManager` (`YYYYMMDD-HHMMSS-xxxx`, queueing, timeouts, Windows `taskkill /T /F` / POSIX `killpg` tree kill, `jobs.json` `lost` recovery); coverage `argLine` pitfall check; mutation `target_classes` guard (`*` refused without `all=True`), minimal byte-preserving `pom.xml` injection with diff, `<parseSurefireConfig>false</parseSurefireConfig>`, console summary + red-suite reporting.

Tests: 49/50 passed with `TESTGAP_IT_MAVEN=1` (47 unit + 2 live Maven integration tests passed; 1 skipped: Windows `os.symlink` privilege check `[WinError 1314]` in `test_workcopy_rejects_symlink_escape`); without `TESTGAP_IT_MAVEN=1`: 47/50 passed (3 skipped: 1 Windows symlink + 2 gated Maven integration tests); wheel smoke `SMOKE OK (15 tools, 4 prompts, mutators OK)`.
Real captures: all real fixtures under `tests/fixtures/real/` verified in Phase 2–6.
Decisions: DEC-001 through DEC-009 recorded in `DECISIONS.md`
Known gaps: none
Next: Complete — ready to publish.
