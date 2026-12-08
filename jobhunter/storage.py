"""SQLite storage: jobs, runs and your application tracker.

The database file lives in the private data repo, so your tracker never goes public.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jobhunter.models import Job

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    key            TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    company        TEXT NOT NULL,
    location       TEXT,
    city           TEXT,
    in_india       INTEGER,
    work_mode      TEXT,
    exp_min        REAL,
    exp_max        REAL,
    exp_source     TEXT,
    salary_min_lpa REAL,
    salary_max_lpa REAL,
    salary_text    TEXT,
    skills         TEXT,      -- JSON list
    description    TEXT,
    apply_url      TEXT,
    links          TEXT,      -- JSON list of {source, url}
    sources        TEXT,      -- comma separated, for quick filtering
    posted_at      TEXT,
    first_seen     TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    is_open        INTEGER NOT NULL DEFAULT 1,
    track          TEXT,
    score          REAL,
    category       TEXT,
    reasons        TEXT,      -- JSON list
    parts          TEXT,      -- JSON dict of score components
    excluded       TEXT
);
CREATE INDEX IF NOT EXISTS ix_jobs_first_seen ON jobs(first_seen);
CREATE INDEX IF NOT EXISTS ix_jobs_category  ON jobs(category);

CREATE TABLE IF NOT EXISTS runs (
    run_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    status       TEXT,
    scanned      INTEGER,
    unique_jobs  INTEGER,
    new_jobs     INTEGER,
    new_matches  INTEGER,
    source_stats TEXT        -- JSON
);

CREATE TABLE IF NOT EXISTS applications (
    key        TEXT PRIMARY KEY,
    status     TEXT NOT NULL,   -- shortlisted / applied / interview / offer / rejected / skipped
    applied_on TEXT,
    follow_up  TEXT,
    notes      TEXT,
    updated_at TEXT NOT NULL
);
"""

APPLICATION_STATUSES = ["shortlisted", "applied", "interview", "offer", "rejected", "skipped"]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.commit()
        self.db.close()

    # ------------------------------------------------------------------ jobs
    def existing_keys(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT key FROM jobs")}

    def upsert(self, job: Job, seen_at: str) -> bool:
        """Insert or refresh a job. Returns True when the job is new."""
        row = self.db.execute("SELECT links, first_seen, description FROM jobs WHERE key = ?",
                              (job.key,)).fetchone()
        links = job.links
        if row:
            old = json.loads(row["links"] or "[]")
            seen = {(l["source"], l["url"]) for l in old}
            links = old + [l for l in job.links if (l["source"], l["url"]) not in seen]
        values = dict(
            key=job.key, title=job.title, company=job.company, location=job.location, city=job.city,
            in_india=None if job.in_india is None else int(job.in_india), work_mode=job.work_mode,
            exp_min=job.exp_min, exp_max=job.exp_max, exp_source=job.exp_source,
            salary_min_lpa=job.salary_min_lpa, salary_max_lpa=job.salary_max_lpa,
            salary_text=job.salary_text, skills=json.dumps(job.skills),
            description=(row["description"] if row and len(row["description"] or "") > len(job.description)
                         else job.description),
            apply_url=job.apply_url, links=json.dumps(links),
            sources=",".join(sorted({l["source"] for l in links})),
            posted_at=job.posted_at.isoformat() if job.posted_at else None,
            first_seen=row["first_seen"] if row else seen_at, last_seen=seen_at, is_open=1,
            track=job.track, score=job.score, category=job.category,
            reasons=json.dumps(job.reasons), parts=json.dumps(job.parts), excluded=job.excluded,
        )
        cols = ", ".join(values)
        marks = ", ".join(f":{c}" for c in values)
        updates = ", ".join(f"{c}=excluded.{c}" for c in values if c not in ("key", "first_seen"))
        self.db.execute(f"INSERT INTO jobs ({cols}) VALUES ({marks}) "
                        f"ON CONFLICT(key) DO UPDATE SET {updates}", values)
        return row is None

    def close_stale(self, days: int) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        cur = self.db.execute("UPDATE jobs SET is_open = 0 WHERE is_open = 1 AND last_seen < ?", (cutoff,))
        return cur.rowcount

    def jobs(self, where: str = "1=1", params: tuple = ()) -> list[dict]:
        sql = f"""SELECT j.*, a.status AS app_status, a.applied_on, a.follow_up, a.notes AS app_notes
                  FROM jobs j LEFT JOIN applications a ON a.key = j.key
                  WHERE {where} ORDER BY j.score DESC, j.first_seen DESC"""
        out = []
        for r in self.db.execute(sql, params):
            d = dict(r)
            for k in ("skills", "links", "reasons", "parts"):
                d[k] = json.loads(d[k] or ("{}" if k == "parts" else "[]"))
            out.append(d)
        return out

    def find_by_short_id(self, short_id: str) -> dict | None:
        rows = self.db.execute("SELECT key, title, company FROM jobs WHERE key LIKE ?",
                               (short_id.strip().lower() + "%",)).fetchall()
        if len(rows) != 1:
            return None if not rows else {"ambiguous": [dict(r) for r in rows]}
        return dict(rows[0])

    # ------------------------------------------------------------------ tracker
    def set_application(self, key: str, status: str, notes: str = "", follow_up: str = "") -> None:
        status = status.lower().strip()
        if status not in APPLICATION_STATUSES:
            raise ValueError(f"status must be one of {APPLICATION_STATUSES}")
        today = datetime.now(timezone.utc).date().isoformat()
        prev = self.db.execute("SELECT applied_on, notes FROM applications WHERE key = ?", (key,)).fetchone()
        applied_on = (prev["applied_on"] if prev and prev["applied_on"] else
                      (today if status == "applied" else None))
        if not follow_up and status == "applied":
            follow_up = (datetime.now(timezone.utc).date() + timedelta(days=7)).isoformat()
        merged_notes = "; ".join(x for x in [(prev["notes"] if prev else ""), notes] if x)
        self.db.execute(
            """INSERT INTO applications (key, status, applied_on, follow_up, notes, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET status=excluded.status, applied_on=excluded.applied_on,
                 follow_up=COALESCE(NULLIF(excluded.follow_up, ''), applications.follow_up),
                 notes=excluded.notes, updated_at=excluded.updated_at""",
            (key, status, applied_on, follow_up, merged_notes, now_iso()))
        self.db.commit()

    # ------------------------------------------------------------------ runs
    def start_run(self) -> int:
        cur = self.db.execute("INSERT INTO runs (started_at, status) VALUES (?, 'running')", (now_iso(),))
        self.db.commit()
        return cur.lastrowid

    def finish_run(self, run_id: int, status: str, **counts) -> None:
        stats = counts.pop("source_stats", {})
        self.db.execute(
            """UPDATE runs SET finished_at=?, status=?, scanned=?, unique_jobs=?, new_jobs=?,
               new_matches=?, source_stats=? WHERE run_id=?""",
            (now_iso(), status, counts.get("scanned", 0), counts.get("unique_jobs", 0),
             counts.get("new_jobs", 0), counts.get("new_matches", 0), json.dumps(stats), run_id))
        self.db.commit()

    def succeeded_today(self, tz) -> bool:
        """True when a run already finished today (in the given time zone) with a result."""
        today = datetime.now(tz).date()
        for (started, ) in self.db.execute(
                "SELECT started_at FROM runs WHERE status IN ('ok', 'partial') ORDER BY run_id DESC LIMIT 5"):
            if datetime.fromisoformat(started).astimezone(tz).date() == today:
                return True
        return False

    def last_runs(self, n: int = 10) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM runs ORDER BY run_id DESC LIMIT ?", (n,))]
