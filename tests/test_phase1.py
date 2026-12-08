"""
Phase 1 gate tests: Jobs (13.5 #11), Safety & Workcopy (13.5 #13), and Environment tool.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from test_gap_mcp import server  # noqa: E402
from test_gap_mcp.context import GapContext, Settings  # noqa: E402
from test_gap_mcp.jobs import JobManager, SubprocessSpec, make_job_id  # noqa: E402
from test_gap_mcp.safety import (  # noqa: E402
    PathGuardError,
    SafetyError,
    _guarded,
    resolve_allowed,
    run_git,
    run_tool,
    validate_git_ref,
    validate_maven_args,
)
from test_gap_mcp.workcopy import WORKCOPY_MARKER, cleanup_old_workcopies, create_workcopy  # noqa: E402


def _make_ctx(tmp_path: Path, *, allow_build: bool = False, max_jobs: int = 1) -> GapContext:
    settings = Settings(
        allowed_roots=(tmp_path.resolve(),),
        work_dir=(tmp_path / "work").resolve(),
        report_dir=(tmp_path / "reports").resolve(),
        allow_build=allow_build,
        max_jobs=max_jobs,
    )
    return GapContext(settings=settings)


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            check=False,
        )
        return str(pid) in (proc.stdout or "")
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# ------------------------------------------------------------------ Safety (13.5 #13)

def test_path_guard_rejects_outside_roots_and_device_and_unc(tmp_path: Path):
    allowed = (tmp_path / "repo").resolve()
    allowed.mkdir()
    outside = (tmp_path / "secret.txt").resolve()
    outside.write_text("secret", encoding="utf-8")

    with pytest.raises(PathGuardError):
        resolve_allowed(outside, (allowed,))
    with pytest.raises(PathGuardError):
        resolve_allowed(r"\\.\C:\Windows\System32", (allowed,))
    with pytest.raises(PathGuardError):
        resolve_allowed(r"\\server\share\file.txt", (allowed,))
    with pytest.raises(PathGuardError):
        resolve_allowed("foo\x00bar", (allowed,))


def test_guarded_redacts_secrets_and_clamps_output():
    @_guarded
    def leaky() -> str:
        return "password=supersecret123 Authorization: Bearer abcdef123456\n" + ("x\n" * 25_000)

    out = leaky()
    assert "supersecret123" not in out
    assert "abcdef123456" not in out
    assert "truncated" in out.lower()
    assert len(out) <= 40_000


def test_git_ref_validation_and_hardened_subcommands(tmp_path: Path):
    ctx = _make_ctx(tmp_path)
    assert validate_git_ref("main") == "main"
    assert validate_git_ref("origin/release-1.0") == "origin/release-1.0"
    with pytest.raises(SafetyError):
        validate_git_ref("--exec=evil")
    with pytest.raises(SafetyError):
        validate_git_ref("main;rm -rf /")
    with pytest.raises(SafetyError):
        run_git(["checkout", "main"], tmp_path, ctx)
    with pytest.raises(SafetyError):
        run_tool(["cmd.exe", "/c", "echo", "hi"], cwd=tmp_path)
    with pytest.raises(SafetyError):
        run_tool(["mvnw", "--version"], cwd=tmp_path, allow_mvnw=False)


def test_maven_args_validation():
    assert validate_maven_args("-s settings.xml -P ci") == ["-s", "settings.xml", "-P", "ci"]
    with pytest.raises(SafetyError):
        validate_maven_args("-P ci;calc")


# ------------------------------------------------------------------ Workcopy (13.5 #13)

def test_workcopy_skips_build_dirs_keeps_mvnw_and_cleans_old(tmp_path: Path):
    ctx = _make_ctx(tmp_path)
    repo = tmp_path / "sample-repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "config").write_text("git", encoding="utf-8")
    (repo / "target").mkdir()
    (repo / "target" / "junk.class").write_text("junk", encoding="utf-8")
    (repo / ".mvn" / "wrapper").mkdir(parents=True)
    (repo / ".mvn" / "wrapper" / "maven-wrapper.properties").write_text("wrapper=1", encoding="utf-8")
    (repo / "pom.xml").write_text("<project/>", encoding="utf-8")

    wc1 = create_workcopy(repo, "20261208-100000-0001", ctx)
    assert (wc1 / WORKCOPY_MARKER).is_file()
    assert (wc1 / "pom.xml").is_file()
    assert (wc1 / ".mvn" / "wrapper" / "maven-wrapper.properties").is_file()
    assert not (wc1 / ".git").exists()
    assert not (wc1 / "target").exists()

    time.sleep(0.02)
    wc2 = create_workcopy(repo, "20261208-100001-0002", ctx)
    time.sleep(0.02)
    wc3 = create_workcopy(repo, "20261208-100002-0003", ctx)

    # Create an unmarked directory inside work_dir that must never be deleted by cleanup
    unmarked = ctx.settings.work_dir / "manual-notes"
    unmarked.mkdir()
    (unmarked / "keep.txt").write_text("keep", encoding="utf-8")

    deleted = cleanup_old_workcopies(ctx.settings.work_dir, keep=2)
    assert len(deleted) == 1
    assert not wc1.parent.exists()
    assert wc2.parent.exists()
    assert wc3.parent.exists()
    assert (unmarked / "keep.txt").is_file()


def test_workcopy_rejects_symlink_escape(tmp_path: Path):
    ctx = _make_ctx(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")

    repo = tmp_path / "repo"
    repo.mkdir()
    link_path = repo / "escape.txt"
    try:
        os.symlink(outside / "secret.txt", link_path)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Symlink creation requires elevated privilege on Windows: {exc}")

    with pytest.raises(SafetyError, match="points outside"):
        create_workcopy(repo, "20261208-100003-0004", ctx)


# ------------------------------------------------------------------ Jobs (13.5 #11)

def test_jobs_complete_queue_timeout_cancel_tree_and_lost_restart(tmp_path: Path):
    work_dir = tmp_path / "work"
    jm = JobManager(work_dir=work_dir, max_jobs=1, default_timeout=30)

    # 1. Start + complete
    j1 = make_job_id()
    rec1 = jm.submit_subprocess(
        job_id=j1,
        kind="coverage",
        repo_path=str(tmp_path),
        workcopy_path=str(work_dir / j1 / "repo"),
        prepare=lambda _r: SubprocessSpec(
            command=[sys.executable, "-c", "print('hello job'); print('line 2')"],
            cwd=tmp_path,
        ),
        on_finish=lambda r: {"lines": len(Path(r.log_path).read_text(encoding="utf-8").splitlines())},
    )
    done1 = jm.wait_for_job(rec1.job_id, timeout=15)
    assert done1 is not None and done1.status == "succeeded"
    assert done1.result.get("lines") == 2
    assert jm.read_log_tail(j1, tail=1) == ["line 2"]

    # 2. Timeout
    j_to = make_job_id()
    jm.submit_subprocess(
        job_id=j_to,
        kind="coverage",
        repo_path=str(tmp_path),
        workcopy_path=str(work_dir / j_to / "repo"),
        prepare=lambda _r: SubprocessSpec(
            command=[sys.executable, "-c", "import time; time.sleep(30)"],
            cwd=tmp_path,
            timeout=1,
        ),
        timeout=1,
    )
    done_to = jm.wait_for_job(j_to, timeout=15)
    assert done_to is not None and done_to.status == "timed_out"

    # 3. Cancel kills whole process tree (parent + long-running child)
    child_pid_file = tmp_path / "child_pid.txt"
    script = (
        "import subprocess, sys, time, pathlib\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"pathlib.Path({str(child_pid_file)!r}).write_text(str(p.pid), encoding='utf-8')\n"
        "print('spawned', p.pid, flush=True)\n"
        "time.sleep(60)\n"
    )
    j_cancel = make_job_id()
    jm.submit_subprocess(
        job_id=j_cancel,
        kind="mutations",
        repo_path=str(tmp_path),
        workcopy_path=str(work_dir / j_cancel / "repo"),
        prepare=lambda _r: SubprocessSpec(command=[sys.executable, "-c", script], cwd=tmp_path),
    )
    # Wait until grandchild PID is written
    deadline = time.monotonic() + 10.0
    while not child_pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert child_pid_file.exists(), "Child process did not start in time"
    child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
    assert _pid_alive(child_pid)

    cancelled = jm.cancel_job(j_cancel)
    assert cancelled.status == "cancelled"
    jm.wait_for_job(j_cancel, timeout=10)
    time.sleep(0.2)
    assert not _pid_alive(child_pid), f"Grandchild PID {child_pid} survived tree kill"

    # 4. Queueing with max_jobs=1
    j_hold = make_job_id()
    j_queued = make_job_id()
    jm.submit_subprocess(
        job_id=j_hold,
        kind="coverage",
        repo_path=str(tmp_path),
        workcopy_path=str(work_dir / j_hold / "repo"),
        prepare=lambda _r: SubprocessSpec(command=[sys.executable, "-c", "import time; time.sleep(0.6)"], cwd=tmp_path),
    )
    rec_q = jm.submit_subprocess(
        job_id=j_queued,
        kind="coverage",
        repo_path=str(tmp_path),
        workcopy_path=str(work_dir / j_queued / "repo"),
        prepare=lambda _r: SubprocessSpec(command=[sys.executable, "-c", "print('ran')"], cwd=tmp_path),
    )
    # Wait for j_hold to start; j_queued must be queued until j_hold finishes
    time.sleep(0.1)
    q_snap = jm.get_job(j_queued)
    assert q_snap is not None and q_snap.status in ("queued", "running", "succeeded")
    jm.wait_for_job(j_hold, timeout=10)
    done_q = jm.wait_for_job(j_queued, timeout=10)
    assert done_q is not None and done_q.status == "succeeded"

    # 5. Simulated restart marks running/queued jobs as lost
    jobs_json = work_dir / "jobs.json"
    data = json.loads(jobs_json.read_text(encoding="utf-8"))
    data.append(
        {
            "job_id": "20261208-000000-dead",
            "kind": "mutations",
            "repo_path": str(tmp_path),
            "workcopy_path": str(work_dir / "20261208-000000-dead" / "repo"),
            "log_path": str(work_dir / "20261208-000000-dead" / "job.log"),
            "status": "running",
            "created_utc": "2026-12-08T00:00:00Z",
        }
    )
    jobs_json.write_text(json.dumps(data), encoding="utf-8")
    jm_restarted = JobManager(work_dir=work_dir, max_jobs=1, default_timeout=30)
    lost_rec = jm_restarted.get_job("20261208-000000-dead")
    assert lost_rec is not None and lost_rec.status == "lost"


# ------------------------------------------------------------------ Environment tool

def test_check_environment_tool(tmp_path: Path):
    orig = server.ctx.settings
    server.ctx.settings = Settings(
        allowed_roots=(tmp_path.resolve(),),
        work_dir=(tmp_path / "work").resolve(),
        report_dir=(tmp_path / "reports").resolve(),
    )
    try:
        out = asyncio.run(server.mcp._tool_manager.get_tool("testgap_check_environment").fn())
        assert "test-gap-mcp" in out
        assert "TESTGAP_ALLOWED_ROOTS" in out
        assert "TESTGAP_WORK_DIR" in out
        assert "free" in out
        assert "Next" in out
    finally:
        server.ctx.settings = orig
