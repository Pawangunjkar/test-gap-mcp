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
