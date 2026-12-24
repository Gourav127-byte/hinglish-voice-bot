"""JARVIS EVOLVE — Phase F2: Recurring Scheduled Background Jobs (clean-room Python).

SQLite-backed recurring job scheduler that runs continuously across STANDBY and
ACTIVE states without blocking audio or the HUD:
  - Supports: once, daily, weekdays, weekly, or 'every N minutes/hours' (>= 5m).
  - Missed runs while JARVIS was offline trigger ONE catch-up run (never a stack).
  - Exposes 3 safe NON_BLOCKING tools: schedule_job, list_jobs, manage_job.
"""

from __future__ import annotations

import asyncio
import datetime
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from google.genai import types

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_JOBS_DB = BASE_DIR / "jarvis_memory.db"
MAX_JOBS = 30

INTERVAL_RE = re.compile(r"^every\s+(\d+)\s*(m|min|mins|minute|minutes|h|hr|hrs|hour|hours)$", re.IGNORECASE)


def parse_repeat_spec(repeat: Optional[str]) -> Optional[str]:
    """Normalize and validate repeat spec: '', 'daily', 'weekdays', 'weekly', 'every N minutes/hours'."""
    raw = (repeat or "").strip().lower()
    if not raw or raw in ("none", "once"):
        return None
    if raw in ("daily", "weekdays", "weekly"):
        return raw
    m = INTERVAL_RE.match(raw)
    if m:
        val = int(m.group(1))
        unit = m.group(2)[0]
        minutes = val * 60 if unit == "h" else val
        if minutes < 5:
            raise ValueError("Minimum repeat interval is 5 minutes.")
        return f"every {minutes}m"
    raise ValueError(
        f"Invalid repeat '{repeat}'. Use: daily, weekdays, weekly, or 'every 30 minutes'."
    )


def compute_next_run(repeat_spec: Optional[str], from_dt: datetime.datetime) -> Optional[datetime.datetime]:
    """Advance strictly past `from_dt` so missed offline runs collapse into one catch-up."""
    if not repeat_spec:
        return None
    if repeat_spec == "daily":
        return from_dt + datetime.timedelta(days=1)
    if repeat_spec == "weekly":
        return from_dt + datetime.timedelta(weeks=1)
    if repeat_spec == "weekdays":
        nxt = from_dt + datetime.timedelta(days=1)
        while nxt.weekday() >= 5:  # 5=Sat, 6=Sun
            nxt += datetime.timedelta(days=1)
        return nxt
    m = re.match(r"^every (\d+)m$", repeat_spec)
    if m:
        return from_dt + datetime.timedelta(minutes=int(m.group(1)))
    return None


@dataclass
class ScheduledJob:
    id: str
    title: str
    brief: str
    repeat_spec: Optional[str]
    next_run_at: Optional[str]
    paused: bool
    runs: int
    last_run_at: Optional[str]


class JobStore:
    """Thread-safe SQLite store for recurring JARVIS jobs."""

    def __init__(self, db_path: Path | str = DEFAULT_JOBS_DB):
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS scheduled_jobs (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    brief TEXT NOT NULL,
                    repeat_spec TEXT,
                    next_run_at TEXT,
                    paused INTEGER NOT NULL DEFAULT 0,
                    runs INTEGER NOT NULL DEFAULT 0,
                    last_run_at TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def add_job(
        self,
        title: str,
        brief: str,
        delay_minutes: float = 60.0,
        repeat: Optional[str] = None,
        now: Optional[datetime.datetime] = None,
    ) -> ScheduledJob:
        clean_title = (title or "").strip()[:80]
        clean_brief = (brief or "").strip()[:2000]
        if not clean_title or not clean_brief:
            raise ValueError("Both title and brief are required.")
        if delay_minutes < 0:
            raise ValueError("delay_minutes must be >= 0.")
        spec = parse_repeat_spec(repeat)

        cur_now = now or datetime.datetime.now()
        first_run = cur_now + datetime.timedelta(minutes=float(delay_minutes))
        if spec == "weekdays" and first_run.weekday() >= 5:
            while first_run.weekday() >= 5:
                first_run += datetime.timedelta(days=1)

        with self._lock, self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM scheduled_jobs").fetchone()[0]
            if count >= MAX_JOBS:
                raise ValueError(f"Maximum of {MAX_JOBS} scheduled jobs reached.")
            jid = f"j{uuid.uuid4().hex[:6]}"
            conn.execute(
                """
                INSERT INTO scheduled_jobs
                (id, title, brief, repeat_spec, next_run_at, paused, runs, last_run_at, created_at)
                VALUES (?, ?, ?, ?, ?, 0, 0, NULL, ?)
                """,
                (
                    jid,
                    clean_title,
                    clean_brief,
                    spec,
                    first_run.isoformat(timespec="seconds"),
                    cur_now.isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
        return self.get_job(jid)  # type: ignore[return-value]

    def get_job(self, job_id: str) -> Optional[ScheduledJob]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
            return self._row_to_job(row) if row else None

    def list_jobs(self) -> list[ScheduledJob]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM scheduled_jobs ORDER BY paused ASC, next_run_at ASC"
            ).fetchall()
            return [self._row_to_job(r) for r in rows]

    def set_paused(self, job_id: str, paused: bool, now: Optional[datetime.datetime] = None) -> bool:
        cur_now = now or datetime.datetime.now()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                return False
            next_at = row["next_run_at"]
            if not paused and row["repeat_spec"] and next_at:
                try:
                    dt = datetime.datetime.fromisoformat(next_at)
                    if dt <= cur_now:
                        nxt = compute_next_run(row["repeat_spec"], cur_now)
                        next_at = nxt.isoformat(timespec="seconds") if nxt else None
                except ValueError:
                    pass
            conn.execute(
                "UPDATE scheduled_jobs SET paused = ?, next_run_at = ? WHERE id = ?",
                (1 if paused else 0, next_at, job_id),
            )
            conn.commit()
            return True

    def remove_job(self, job_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM scheduled_jobs WHERE id = ?", (job_id,))
            conn.commit()
            return cur.rowcount > 0

    def take_due_jobs(self, now: Optional[datetime.datetime] = None) -> list[ScheduledJob]:
        """Return due jobs and advance repeating schedules past `now` atomically."""
        cur_now = now or datetime.datetime.now()
        now_iso = cur_now.isoformat(timespec="seconds")
        fired: list[ScheduledJob] = []

        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM scheduled_jobs
                WHERE paused = 0 AND next_run_at IS NOT NULL AND next_run_at <= ?
                ORDER BY next_run_at ASC
                """,
                (now_iso,),
            ).fetchall()

            for r in rows:
                nxt = compute_next_run(r["repeat_spec"], cur_now)
                nxt_iso = nxt.isoformat(timespec="seconds") if nxt else None
                conn.execute(
                    """
                    UPDATE scheduled_jobs
                    SET next_run_at = ?, runs = runs + 1, last_run_at = ?
                    WHERE id = ?
                    """,
                    (nxt_iso, now_iso, r["id"]),
                )
                fired.append(self._row_to_job(r))
            conn.commit()
        return fired

    @staticmethod
    def _row_to_job(r: sqlite3.Row) -> ScheduledJob:
        return ScheduledJob(
            id=r["id"],
            title=r["title"],
            brief=r["brief"],
            repeat_spec=r["repeat_spec"],
            next_run_at=r["next_run_at"],
            paused=bool(r["paused"]),
            runs=int(r["runs"]),
            last_run_at=r["last_run_at"],
        )


class ScheduledJobService:
    """Async background loop checking due jobs across STANDBY and ACTIVE states."""

    def __init__(
        self,
        store: JobStore,
        poll_interval: float = 5.0,
        on_due: Optional[Callable[[ScheduledJob], None]] = None,
    ):
        self.store = store
        self.poll_interval = poll_interval
        self.on_due = on_due
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="jarvis-job-watcher")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                due_jobs = await asyncio.to_thread(self.store.take_due_jobs)
                for job in due_jobs:
                    if not self.on_due:
                        continue
                    try:
                        import inspect
                        if inspect.iscoroutinefunction(self.on_due):
                            await self.on_due(job)
                        else:
                            # Run synchronous notifications (e.g. winsound.Beep) off the event loop thread
                            await asyncio.to_thread(self.on_due, job)
                    except Exception as notify_exc:
                        print(f"\n[JOB NOTIFY ERROR] {notify_exc}", flush=True)
            except Exception as exc:
                print(f"\n[JOB WATCHER ERROR] {exc}", flush=True)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval)
            except asyncio.TimeoutError:
                continue


default_job_store = JobStore()


# ---------- Gemini Live Tool Functions ----------

def schedule_job(title: str, brief: str, delay_minutes: float = 60.0, repeat: str = "daily") -> str:
    try:
        j = default_job_store.add_job(title=title, brief=brief, delay_minutes=float(delay_minutes), repeat=repeat)
        rep = j.repeat_spec or "once"
        return f"Scheduled job {j.id} ('{j.title}', {rep}), next run at {j.next_run_at}."
    except Exception as exc:
        return f"Could not schedule job: {exc}"


def list_jobs() -> str:
    jobs = default_job_store.list_jobs()
    if not jobs:
        return "No scheduled background jobs configured."
    lines = []
    for j in jobs:
        st = "PAUSED" if j.paused else (j.next_run_at or "done")
        rep = j.repeat_spec or "once"
        lines.append(f"{j.id}: {j.title} [{rep}, runs={j.runs}, next={st}]")
    return "Jobs: " + " | ".join(lines)


def manage_job(job_id: str, action: str) -> str:
    act = (action or "").strip().lower()
    jid = (job_id or "").strip()
    if act == "pause":
        return f"Paused job {jid}." if default_job_store.set_paused(jid, True) else f"Job '{jid}' not found."
    if act == "resume":
        return f"Resumed job {jid}." if default_job_store.set_paused(jid, False) else f"Job '{jid}' not found."
    if act in ("remove", "delete"):
        return f"Removed job {jid}." if default_job_store.remove_job(jid) else f"Job '{jid}' not found."
    return "Unsupported action. Use: pause, resume, or remove."


JOB_TOOL_FUNCTIONS = {
    "schedule_job": schedule_job,
    "list_jobs": list_jobs,
    "manage_job": manage_job,
}

JOB_TOOL_DECLARATIONS = [
    types.FunctionDeclaration(
        name="schedule_job",
        description=(
            "Schedules a recurring or one-off background task in SQLite "
            "(repeat: 'daily', 'weekdays', 'weekly', 'every 30 minutes', or 'once')."
        ),
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {
                "title": {"type": "STRING", "description": "Short 2-5 word job title."},
                "brief": {"type": "STRING", "description": "What JARVIS should remind/do when the job runs."},
                "delay_minutes": {"type": "NUMBER", "description": "Minutes until first run (default 60)."},
                "repeat": {"type": "STRING", "description": "daily, weekdays, weekly, every 30 minutes, or once."},
            },
            "required": ["title", "brief"],
        },
    ),
    types.FunctionDeclaration(
        name="list_jobs",
        description="Lists all scheduled recurring background jobs.",
        behavior="NON_BLOCKING",
        parameters={"type": "OBJECT", "properties": {}},
    ),
    types.FunctionDeclaration(
        name="manage_job",
        description="Pauses, resumes, or removes a scheduled job by its ID.",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {
                "job_id": {"type": "STRING", "description": "Job ID (e.g. j1a2b3c)."},
                "action": {"type": "STRING", "description": "One of: pause, resume, remove."},
            },
            "required": ["job_id", "action"],
        },
    ),
]
