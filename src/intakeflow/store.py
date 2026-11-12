"""Job persistence (SQLite) and original-file storage."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .models import Job, get_path, utcnow


class JobStore:
    def __init__(self, data_dir: Path):
        self.dir = data_dir
        self.files = data_dir / "files"
        self.files.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(data_dir / "jobs.db"), check_same_thread=False)
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, tenant TEXT, source TEXT, message_id TEXT, sha256 TEXT,
                status TEXT, document_type TEXT, created_at TEXT, updated_at TEXT, body TEXT)"""
        )
        self.db.execute("CREATE INDEX IF NOT EXISTS jobs_sha ON jobs(sha256)")
        self.db.execute("CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status)")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS events (job_id TEXT, at TEXT, actor TEXT, action TEXT, detail TEXT)"
        )
        self.db.commit()

    # ------------------------------------------------------------------ files

    def save_file(self, sha: str, data: bytes) -> Path:
        p = self.files / f"{sha}.pdf"
        if not p.exists():
            p.write_bytes(data)
        return p

    def load_file(self, sha: str) -> bytes | None:
        p = self.files / f"{sha}.pdf"
        return p.read_bytes() if p.exists() else None

    # ------------------------------------------------------------------ jobs

    def save(self, job: Job) -> None:
        job.updated_at = utcnow()
        with self._lock:
            self.db.execute(
                "INSERT OR REPLACE INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?)",
                (job.id, job.tenant, job.source, job.message_id, job.sha256, job.status, job.document_type,
                 job.created_at.isoformat(), job.updated_at.isoformat(), job.model_dump_json()),
            )
            self.db.commit()

    def get(self, job_id: str) -> Job | None:
        row = self.db.execute("SELECT body FROM jobs WHERE id=?", (job_id,)).fetchone()
        return Job.model_validate_json(row[0]) if row else None

    def list(self, status: str | None = None, limit: int = 200) -> list[Job]:
        if status:
            rows = self.db.execute(
                "SELECT body FROM jobs WHERE status=? ORDER BY created_at DESC LIMIT ?", (status, limit)
            ).fetchall()
        else:
            rows = self.db.execute("SELECT body FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [Job.model_validate_json(r[0]) for r in rows]

    def seen(self, sha256: str) -> bool:
        """True if this exact file was already processed (any status except failed)."""
        row = self.db.execute(
            "SELECT 1 FROM jobs WHERE sha256=? AND status NOT IN ('failed') LIMIT 1", (sha256,)
        ).fetchone()
        return row is not None

    def counts(self) -> dict[str, int]:
        return dict(self.db.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall())

    def already_exported(self, document_type: str, field: str, value: Any, scope_field: str | None, scope_value: Any) -> bool:
        rows = self.db.execute(
            "SELECT body FROM jobs WHERE status='exported' AND document_type=?", (document_type,)
        ).fetchall()
        norm = lambda v: str(v or "").strip().upper()  # noqa: E731
        for (body,) in rows:
            j = Job.model_validate_json(body)
            if not j.document:
                continue
            ctx = j.document.to_plain()
            if norm(get_path(ctx, field)) == norm(value):
                if scope_field is None or norm(get_path(ctx, scope_field)) == norm(scope_value):
                    return True
        return False

    def event(self, job_id: str, actor: str, action: str, detail: Any = None) -> None:
        with self._lock:
            self.db.execute(
                "INSERT INTO events VALUES (?,?,?,?,?)",
                (job_id, utcnow().isoformat(), actor, action, json.dumps(detail, default=str) if detail else None),
            )
            self.db.commit()

    def events(self, job_id: str) -> list[dict]:
        rows = self.db.execute("SELECT at, actor, action, detail FROM events WHERE job_id=? ORDER BY at", (job_id,)).fetchall()
        return [{"at": a, "actor": b, "action": c, "detail": json.loads(d) if d else None} for a, b, c, d in rows]
