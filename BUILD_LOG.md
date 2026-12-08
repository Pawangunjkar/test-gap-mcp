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
