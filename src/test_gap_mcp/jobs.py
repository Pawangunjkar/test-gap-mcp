"""
Background job manager for Maven coverage/mutation runs with process-tree cancellation,
queueing, timeout enforcement, log tailing, and restart recovery (`lost` status).

Author: Pawan Gunjkar (pawangunjkar@gmail.com)
"""

from __future__ import annotations

import json
import os
import secrets
import signal
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from test_gap_mcp.safety import SafetyError

TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timed_out", "lost"})


def _utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_job_id() -> str:
    """Return a unique job id in `YYYYMMDD-HHMMSS-xxxx` format."""
    stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{secrets.token_hex(2)}"


def _kill_process_tree(pid: int) -> None:
    """Terminate a process and all its children on Windows or POSIX."""
    if pid <= 0:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )
        except Exception:
            pass
    else:
        try:
            pgid = os.getpgid(pid)
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except Exception:
            try:
                os.kill(pid, signal.SIGKILL)
            except Exception:
                pass


@dataclass
class JobRecord:
    job_id: str
    kind: str  # "coverage" | "mutations" | "custom"
    repo_path: str
    workcopy_path: str
    log_path: str
    status: str = "queued"  # queued | running | succeeded | failed | cancelled | timed_out | lost
    created_utc: str = field(default_factory=_utc_now_iso)
    started_utc: str = ""
    finished_utc: str = ""
    exit_code: Optional[int] = None
    command: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    result: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    pid: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "JobRecord":
        return cls(
            job_id=str(raw.get("job_id", "")),
            kind=str(raw.get("kind", "custom")),
            repo_path=str(raw.get("repo_path", "")),
            workcopy_path=str(raw.get("workcopy_path", "")),
            log_path=str(raw.get("log_path", "")),
            status=str(raw.get("status", "lost")),
            created_utc=str(raw.get("created_utc", "")),
            started_utc=str(raw.get("started_utc", "")),
            finished_utc=str(raw.get("finished_utc", "")),
            exit_code=raw.get("exit_code"),
            command=list(raw.get("command") or []),
            warnings=list(raw.get("warnings") or []),
            result=dict(raw.get("result") or {}),
            error=str(raw.get("error", "")),
            pid=raw.get("pid"),
        )


@dataclass
class SubprocessSpec:
    """Command specification returned by a job preparation function."""

    command: list[str]
    cwd: Path
    env: Optional[dict[str, str]] = None
    timeout: Optional[int] = None
    warnings: list[str] = field(default_factory=list)


class JobManager:
    """Thread-safe background job runner persisted to `<work_dir>/jobs.json`."""

    def __init__(self, work_dir: Path, max_jobs: int = 1, default_timeout: int = 3600) -> None:
        self.work_dir = work_dir.resolve()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.jobs_file = self.work_dir / "jobs.json"
        self.max_jobs = max(1, int(max_jobs))
        self.default_timeout = max(1, int(default_timeout))
        self._lock = threading.RLock()
        self._semaphore = threading.Semaphore(self.max_jobs)
        self._jobs: dict[str, JobRecord] = {}
        self._procs: dict[str, subprocess.Popen[str]] = {}
        self._cancelled: set[str] = set()
        self._threads: dict[str, threading.Thread] = {}
        self._load_and_mark_lost()

    def _load_and_mark_lost(self) -> None:
        if not self.jobs_file.is_file():
            return
        try:
            raw_list = json.loads(self.jobs_file.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return
        if not isinstance(raw_list, list):
            return
        changed = False
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            rec = JobRecord.from_dict(item)
            if not rec.job_id:
                continue
            if rec.status in ("queued", "running"):
                rec.status = "lost"
                rec.finished_utc = rec.finished_utc or _utc_now_iso()
                rec.error = rec.error or "Server restarted before job completed."
                rec.pid = None
                changed = True
            self._jobs[rec.job_id] = rec
        if changed:
            self._persist_locked()

    def _persist_locked(self) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        ordered = sorted(self._jobs.values(), key=lambda j: j.created_utc)
        payload = json.dumps([j.to_dict() for j in ordered], indent=2)
        tmp = self.jobs_file.with_suffix(".json.tmp")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(self.jobs_file)

    def submit_subprocess(
        self,
        *,
        job_id: str,
        kind: str,
        repo_path: str,
        workcopy_path: str,
        prepare: Callable[[JobRecord], SubprocessSpec],
        on_finish: Optional[Callable[[JobRecord], dict[str, Any]]] = None,
        timeout: Optional[int] = None,
    ) -> JobRecord:
        """Queue a background subprocess job and return its initial `JobRecord` immediately."""
        job_dir = self.work_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        log_path = job_dir / "job.log"

        rec = JobRecord(
            job_id=job_id,
            kind=kind,
            repo_path=repo_path,
            workcopy_path=workcopy_path,
            log_path=str(log_path),
            status="queued",
        )
        with self._lock:
            self._jobs[job_id] = rec
            self._persist_locked()

        effective_timeout = max(1, int(timeout or self.default_timeout))
        t = threading.Thread(
            target=self._run_worker,
            args=(job_id, prepare, on_finish, effective_timeout),
            name=f"testgap-job-{job_id}",
            daemon=True,
        )
        with self._lock:
            self._threads[job_id] = t
        t.start()
        return rec

    def _run_worker(
        self,
        job_id: str,
        prepare: Callable[[JobRecord], SubprocessSpec],
        on_finish: Optional[Callable[[JobRecord], dict[str, Any]]],
        timeout_sec: int,
    ) -> None:
        self._semaphore.acquire()
        proc: Optional[subprocess.Popen[str]] = None
        try:
            with self._lock:
                rec = self._jobs[job_id]
                if job_id in self._cancelled:
                    rec.status = "cancelled"
                    rec.finished_utc = _utc_now_iso()
                    self._persist_locked()
                    return
                rec.status = "running"
                rec.started_utc = _utc_now_iso()
                self._persist_locked()

            spec = prepare(rec)
            eff_timeout = max(1, int(spec.timeout or timeout_sec))

            with self._lock:
                rec.command = list(spec.command)
                if spec.warnings:
                    rec.warnings.extend(spec.warnings)
                self._persist_locked()

            env = os.environ.copy()
            if spec.env:
                env.update(spec.env)

            popen_kwargs: dict[str, Any] = {
                "cwd": str(spec.cwd),
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "env": env,
                "shell": False,
            }
            if os.name == "nt":
                popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                popen_kwargs["start_new_session"] = True

            log_path = Path(rec.log_path)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("w", encoding="utf-8", errors="replace") as log_fh:
                proc = subprocess.Popen(spec.command, **popen_kwargs)
                with self._lock:
                    self._procs[job_id] = proc
                    rec.pid = proc.pid
                    self._persist_locked()

                timed_out = False

                def _watchdog() -> None:
                    nonlocal timed_out
                    timed_out = True
                    _kill_process_tree(proc.pid)

                timer = threading.Timer(eff_timeout, _watchdog)
                timer.daemon = True
                timer.start()
                try:
                    if proc.stdout is not None:
                        for line in proc.stdout:
                            log_fh.write(line)
                            log_fh.flush()
                    proc.wait()
                finally:
                    timer.cancel()

            rc = proc.returncode
            with self._lock:
                self._procs.pop(job_id, None)
                rec.pid = None
                rec.exit_code = rc
                rec.finished_utc = _utc_now_iso()
                if job_id in self._cancelled:
                    rec.status = "cancelled"
                elif timed_out:
                    rec.status = "timed_out"
                    rec.error = f"Job timed out after {eff_timeout}s."
                elif rc == 0:
                    rec.status = "succeeded"
                else:
                    rec.status = "failed"
                    rec.error = f"Command exited with code {rc}."
                self._persist_locked()

            if on_finish is not None and rec.status in ("succeeded", "failed"):
                try:
                    parsed = on_finish(rec)
                    with self._lock:
                        rec.result = parsed or {}
                        self._persist_locked()
                except Exception as exc:
                    with self._lock:
                        rec.warnings.append(f"Post-processing error: {type(exc).__name__}: {exc}")
                        self._persist_locked()
        except Exception as exc:
            with self._lock:
                rec = self._jobs.get(job_id)
                if rec is not None and rec.status not in TERMINAL_STATUSES:
                    rec.status = "cancelled" if job_id in self._cancelled else "failed"
                    rec.finished_utc = _utc_now_iso()
                    rec.error = f"{type(exc).__name__}: {exc}"
                    rec.pid = None
                    self._persist_locked()
        finally:
            with self._lock:
                self._procs.pop(job_id, None)
            self._semaphore.release()

    def get_job(self, job_id: str) -> Optional[JobRecord]:
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self) -> list[JobRecord]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created_utc, reverse=True)

    def cancel_job(self, job_id: str) -> JobRecord:
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None:
                raise SafetyError(f"❌ Unknown job_id: {job_id!r}")
            if rec.status in TERMINAL_STATUSES:
                return rec
            self._cancelled.add(job_id)
            proc = self._procs.get(job_id)
            pid = proc.pid if proc is not None else rec.pid
            if rec.status == "queued":
                rec.status = "cancelled"
                rec.finished_utc = _utc_now_iso()
                rec.error = "Cancelled while queued."
                self._persist_locked()
                return rec
        if pid:
            _kill_process_tree(pid)
        with self._lock:
            rec = self._jobs[job_id]
            if rec.status not in TERMINAL_STATUSES:
                rec.status = "cancelled"
                rec.finished_utc = _utc_now_iso()
                rec.error = "Cancelled by user."
                rec.pid = None
                self._persist_locked()
            return rec

    def read_log_tail(self, job_id: str, tail: int = 40) -> list[str]:
        rec = self.get_job(job_id)
        if rec is None:
            return []
        lp = Path(rec.log_path)
        if not lp.is_file():
            return []
        lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()
        if tail <= 0:
            return []
        return lines[-tail:]

    def wait_for_job(self, job_id: str, timeout: float = 30.0) -> Optional[JobRecord]:
        """Helper for tests: wait for a job thread to finish."""
        with self._lock:
            th = self._threads.get(job_id)
        if th is not None:
            th.join(timeout=timeout)
        return self.get_job(job_id)
