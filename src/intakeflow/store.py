"""Persistence: jobs, audit events, the upload queue, learned matches, users and files.

SQLite in the data directory by default; any Postgres database when
`storage.database_url` is set. Original files always live in `data_dir/files`,
named by SHA-256.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from .instructions import Instructions
from .models import Job, get_path, new_id, utcnow

SCHEMA_VERSION = 2
md = sa.MetaData()

jobs_t = sa.Table(
    "jobs", md,
    sa.Column("id", sa.Text, primary_key=True), sa.Column("tenant", sa.Text), sa.Column("source", sa.Text),
    sa.Column("message_id", sa.Text), sa.Column("sha256", sa.Text), sa.Column("status", sa.Text),
    sa.Column("document_type", sa.Text), sa.Column("created_at", sa.Text), sa.Column("updated_at", sa.Text),
    sa.Column("body", sa.Text), sa.Column("packet_id", sa.Text), sa.Column("search", sa.Text),
)
events_t = sa.Table(
    "events", md,
    sa.Column("job_id", sa.Text), sa.Column("at", sa.Text), sa.Column("actor", sa.Text),
    sa.Column("action", sa.Text), sa.Column("detail", sa.Text),
)
packets_t = sa.Table(
    "packets", md,
    sa.Column("id", sa.Text, primary_key=True), sa.Column("status", sa.Text), sa.Column("created_at", sa.Text),
    sa.Column("lease_until", sa.Text), sa.Column("attempts", sa.Integer), sa.Column("error", sa.Text),
    sa.Column("body", sa.Text),
)
exported_t = sa.Table(
    "exported_keys", md,
    sa.Column("job_id", sa.Text), sa.Column("document_type", sa.Text), sa.Column("rule", sa.Text),
    sa.Column("value", sa.Text), sa.Column("scope", sa.Text),
)
learned_t = sa.Table(
    "learned", md,
    sa.Column("id", sa.Text, primary_key=True), sa.Column("matcher", sa.Text), sa.Column("field", sa.Text),
    sa.Column("value", sa.Text), sa.Column("scope", sa.Text), sa.Column("body", sa.Text),
    sa.Column("created_at", sa.Text), sa.Column("active", sa.Integer), sa.Column("uses", sa.Integer),
)
users_t = sa.Table(
    "users", md,
    sa.Column("id", sa.Text, primary_key=True), sa.Column("email", sa.Text, unique=True), sa.Column("name", sa.Text),
    sa.Column("role", sa.Text), sa.Column("password_hash", sa.Text), sa.Column("active", sa.Integer),
    sa.Column("created_at", sa.Text), sa.Column("last_login", sa.Text),
)
sessions_t = sa.Table(
    "sessions", md,
    sa.Column("token_hash", sa.Text, primary_key=True), sa.Column("user_id", sa.Text), sa.Column("expires_at", sa.Text),
)
api_keys_t = sa.Table(
    "api_keys", md,
    sa.Column("id", sa.Text, primary_key=True), sa.Column("name", sa.Text), sa.Column("key_hash", sa.Text, unique=True),
    sa.Column("role", sa.Text), sa.Column("created_by", sa.Text), sa.Column("created_at", sa.Text),
    sa.Column("last_used", sa.Text), sa.Column("active", sa.Integer),
)
instructions_t = sa.Table(
    "instructions", md,  # every version is a row; the newest one counts
    sa.Column("name", sa.Text, primary_key=True), sa.Column("version", sa.Integer, primary_key=True), sa.Column("text", sa.Text),
    sa.Column("author", sa.Text), sa.Column("at", sa.Text), sa.Column("note", sa.Text), sa.Column("deleted", sa.Integer),
)
meta_t = sa.Table("meta", md, sa.Column("key", sa.Text, primary_key=True), sa.Column("value", sa.Text))

for _name, _t, _cols in [
    ("jobs_sha", jobs_t, ["sha256"]), ("jobs_status", jobs_t, ["status", "created_at"]),
    ("jobs_created", jobs_t, ["created_at"]), ("jobs_packet", jobs_t, ["packet_id"]),
    ("events_job", events_t, ["job_id"]), ("packets_status", packets_t, ["status", "created_at"]),
    ("exported_lookup", exported_t, ["document_type", "rule", "value"]), ("exported_job", exported_t, ["job_id"]),
    ("learned_lookup", learned_t, ["matcher", "field", "value"]),
]:
    sa.Index(_name, *[_t.c[c] for c in _cols])


def norm_key(v: Any) -> str:
    return str(v if v is not None else "").strip().upper()


def rule_key(field: str, scope_field: str | None) -> str:
    return f"{field}|{scope_field or ''}"


def _row(r: Any) -> dict[str, Any]:
    return dict(r._mapping)


class JobStore:
    def __init__(self, data_dir: Path, database_url: str | None = None):
        self.dir = data_dir
        self.files = data_dir / "files"
        self.files.mkdir(parents=True, exist_ok=True)
        self.url = database_url or f"sqlite:///{(data_dir / 'jobs.db').resolve()}"
        self.is_sqlite = self.url.startswith("sqlite")
        kw: dict[str, Any] = {} if self.is_sqlite else {"pool_pre_ping": True}
        self.engine = sa.create_engine(self.url, **kw)
        if self.is_sqlite:
            @sa.event.listens_for(self.engine, "connect")
            def _pragmas(conn: Any, _: Any) -> None:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA busy_timeout=15000")
                conn.execute("PRAGMA synchronous=NORMAL")
        # SQLite allows one writer; queueing here avoids lock errors under load.
        self._lock = threading.RLock()
        if self.is_sqlite:
            self._migrate()
        else:  # several servers can start at the same moment on one database: one of them sets it up, the others wait
            with self.engine.connect() as c:
                c.execute(sa.text("SELECT pg_advisory_lock(hashtext('intakeflow:' || current_schema()))"))
                try:
                    self._migrate()
                finally:
                    c.execute(sa.text("SELECT pg_advisory_unlock(hashtext('intakeflow:' || current_schema()))"))
                    c.commit()

    def _migrate(self) -> None:
        insp = sa.inspect(self.engine)
        if insp.has_table("jobs"):  # a v0.1 database
            have = {c["name"] for c in insp.get_columns("jobs")}
            with self._write() as c:
                for col in ("packet_id", "search"):
                    if col not in have:
                        c.execute(sa.text(f"ALTER TABLE jobs ADD COLUMN {col} TEXT"))
        md.create_all(self.engine, checkfirst=True)
        for t in md.tables.values():
            have_idx = {i["name"] for i in sa.inspect(self.engine).get_indexes(t.name)}
            for idx in t.indexes:
                if idx.name not in have_idx:
                    idx.create(self.engine)
        self.set_meta("schema_version", str(SCHEMA_VERSION))

    def _write(self):
        store = self

        class _Tx:
            def __enter__(self):
                store._lock.acquire()
                try:
                    self.cm = store.engine.begin()
                    return self.cm.__enter__()
                except BaseException:
                    store._lock.release()
                    raise

            def __exit__(self, *a):
                try:
                    return self.cm.__exit__(*a)
                finally:
                    store._lock.release()

        return _Tx()

    def _all(self, q: Any) -> list[Any]:
        with self.engine.connect() as c:
            return list(c.execute(q).fetchall())

    def _one(self, q: Any) -> Any:
        with self.engine.connect() as c:
            return c.execute(q).first()

    def _upsert(self, conn: Any, t: sa.Table, key: str, values: dict[str, Any]) -> None:
        if conn.execute(t.update().where(t.c[key] == values[key]).values(**values)).rowcount == 0:
            conn.execute(t.insert().values(**values))

    def get_meta(self, key: str) -> str | None:
        r = self._one(sa.select(meta_t.c.value).where(meta_t.c.key == key))
        return r[0] if r else None

    def set_meta(self, key: str, value: str) -> None:
        with self._write() as c:
            self._upsert(c, meta_t, "key", {"key": key, "value": value})

    # ------------------------------------------------------------------ the company's written instructions

    def instruction_versions(self, name: str) -> list[dict[str, Any]]:
        """Newest first."""
        return [_row(r) for r in self._all(sa.select(instructions_t).where(instructions_t.c.name == name).order_by(instructions_t.c.version.desc()))]

    def instruction_files(self) -> list[dict[str, Any]]:
        newest = sa.select(instructions_t.c.name, sa.func.max(instructions_t.c.version).label("v")).group_by(instructions_t.c.name).subquery()
        q = sa.select(instructions_t).join(newest, sa.and_(instructions_t.c.name == newest.c.name, instructions_t.c.version == newest.c.v))
        return [_row(r) for r in self._all(q.where(instructions_t.c.deleted == 0).order_by(instructions_t.c.name))]

    def instructions(self) -> Instructions:
        return Instructions(tuple((r["name"], r["version"], r["text"]) for r in self.instruction_files()))

    def save_instruction(self, name: str, text: str, author: str, based_on: int, note: str = "", deleted: bool = False) -> int | None:
        """The new version's number, or None when someone else saved since `based_on` was opened (0: a new file)."""
        with self._write() as c:
            r = c.execute(sa.select(instructions_t.c.version, instructions_t.c.deleted).where(instructions_t.c.name == name)
                          .order_by(instructions_t.c.version.desc()).limit(1)).first()
            last, live = (r.version, not r.deleted) if r else (0, False)
            if based_on != (last if live else 0):
                return None
            try:
                with c.begin_nested():
                    c.execute(instructions_t.insert().values(name=name, version=last + 1, text=text, author=author, at=utcnow().isoformat(),
                                                             note=note, deleted=int(deleted)))
            except sa.exc.IntegrityError:  # another server saved at the same moment
                return None
        return last + 1

    # ------------------------------------------------------------------ what the model has cost today

    def add_spend(self, day: str, usd: float) -> None:
        with self._write() as c:
            r = c.execute(sa.select(meta_t.c.value).where(meta_t.c.key == f"spend:{day}")).first()
            self._upsert(c, meta_t, "key", {"key": f"spend:{day}", "value": str(round((float(r[0]) if r else 0.0) + usd, 6))})

    def spent(self, day: str) -> float:
        return float(self.get_meta(f"spend:{day}") or 0)

    def ping(self) -> bool:
        return self._one(sa.text("SELECT 1")) is not None

    # ------------------------------------------------------------------ files

    def save_file(self, sha: str, data: bytes, ext: str = "pdf") -> Path:
        p = self.files / f"{sha}.{ext}"
        if not p.exists():
            tmp = p.with_suffix(f".{new_id()}.part")
            tmp.write_bytes(data)
            os.replace(tmp, p)
        return p

    def load_file(self, sha: str, ext: str = "pdf") -> bytes | None:
        p = self.files / f"{sha}.{ext}"
        return p.read_bytes() if p.exists() else None

    # ------------------------------------------------------------------ jobs

    @staticmethod
    def _search_text(job: Job) -> str:
        parts = [job.id, job.sender, job.subject, job.attachment_name]
        if job.document:
            parts += [str(f.value) for f in job.document.header.values() if isinstance(f.value, (str, int, float))]
            parts += [str(v) for v in job.document.resolved.values()]
        return " ".join(parts).lower()[:8000]

    def save(self, job: Job) -> None:
        job.updated_at = utcnow()
        with self._write() as c:
            self._upsert(c, jobs_t, "id", dict(
                id=job.id, tenant=job.tenant, source=job.source, message_id=job.message_id, sha256=job.sha256,
                status=job.status, document_type=job.document_type, created_at=job.created_at.isoformat(),
                updated_at=job.updated_at.isoformat(), body=job.model_dump_json(), packet_id=job.packet_id,
                search=self._search_text(job)))

    def get(self, job_id: str) -> Job | None:
        r = self._one(sa.select(jobs_t.c.body).where(jobs_t.c.id == job_id))
        return Job.model_validate_json(r[0]) if r else None

    def list(self, status: str | None = None, limit: int = 200, offset: int = 0, search: str | None = None,
             document_type: str | None = None) -> list[Job]:
        q = sa.select(jobs_t.c.body).order_by(jobs_t.c.created_at.desc(), jobs_t.c.id).limit(limit).offset(offset)
        if status:
            q = q.where(jobs_t.c.status.in_(status.split(",")))
        if document_type:
            q = q.where(jobs_t.c.document_type == document_type)
        if search:
            q = q.where(jobs_t.c.search.contains(search.lower(), autoescape=True))
        return [Job.model_validate_json(r[0]) for r in self._all(q)]

    def total(self, status: str | None = None, search: str | None = None, document_type: str | None = None) -> int:
        q = sa.select(sa.func.count()).select_from(jobs_t)
        if status:
            q = q.where(jobs_t.c.status.in_(status.split(",")))
        if document_type:
            q = q.where(jobs_t.c.document_type == document_type)
        if search:
            q = q.where(jobs_t.c.search.contains(search.lower(), autoescape=True))
        return self._one(q)[0]

    def since(self, start: datetime) -> list[Job]:
        q = sa.select(jobs_t.c.body).where(jobs_t.c.created_at >= start.isoformat())
        return [Job.model_validate_json(r[0]) for r in self._all(q)]

    def packet_jobs(self, packet_id: str) -> list[Job]:
        if not packet_id:
            return []
        q = sa.select(jobs_t.c.body).where(jobs_t.c.packet_id == packet_id).order_by(jobs_t.c.created_at)
        return [Job.model_validate_json(r[0]) for r in self._all(q)]

    def by_sha(self, sha256: str) -> list[Job]:
        q = sa.select(jobs_t.c.body).where(jobs_t.c.sha256 == sha256).order_by(jobs_t.c.created_at)
        return [Job.model_validate_json(r[0]) for r in self._all(q)]

    def seen(self, sha256: str) -> bool:
        """True if this exact file was already processed (any status except failed)."""
        return self._one(sa.select(jobs_t.c.id).where(
            jobs_t.c.sha256 == sha256, jobs_t.c.status.not_in(["failed"])).limit(1)) is not None

    def delete_unfinished(self, packet_id: str) -> None:
        """Forget half-processed jobs of a packet before it is processed again after a crash."""
        with self._write() as c:
            c.execute(jobs_t.delete().where(jobs_t.c.packet_id == packet_id,
                                            jobs_t.c.status.in_(["received", "processing"])))

    def fail_stale(self) -> int:
        """Jobs left 'processing' by a crash that no queued packet will pick up again."""
        q = sa.select(jobs_t.c.body).where(jobs_t.c.status.in_(["received", "processing"]))
        live, again = set(), set()
        for r in self._all(sa.select(packets_t.c.id, packets_t.c.body).where(packets_t.c.status.in_(["queued", "processing"]))):
            live.add(r.id)
            again.add(json.loads(r.body).get("job_id"))
        n = 0
        for (body,) in self._all(q):
            j = Job.model_validate_json(body)
            if j.packet_id in live or j.id in again:
                continue
            j.status, j.error = "failed", "Processing was interrupted by a restart. Use Retry."
            self.save(j)
            n += 1
        return n

    def counts(self) -> dict[str, int]:
        return {r[0]: r[1] for r in self._all(sa.select(jobs_t.c.status, sa.func.count()).group_by(jobs_t.c.status))}

    # ------------------------------------------------------------------ duplicate detection

    def index_exported(self, job: Job, rules: list[tuple[str, str | None]]) -> None:
        """Remember a delivered document's identifying values so a re-sent copy is caught."""
        if not job.document:
            return
        ctx = job.document.to_plain()
        rows = []
        for field, scope_field in rules:
            v = norm_key(get_path(ctx, field))
            if v:
                rows.append(dict(job_id=job.id, document_type=job.document_type, rule=rule_key(field, scope_field),
                                 value=v, scope=norm_key(get_path(ctx, scope_field)) if scope_field else ""))
        with self._write() as c:
            c.execute(exported_t.delete().where(exported_t.c.job_id == job.id))
            if rows:
                c.execute(exported_t.insert(), rows)

    def reindex_exported(self, rules: dict[str, list[tuple[str, str | None]]]) -> None:
        """Rebuild the duplicate index when the duplicate rules changed (or after an upgrade)."""
        sig = json.dumps(rules, sort_keys=True)
        if self.get_meta("duplicate_rules") == sig:
            return
        for (body,) in self._all(sa.select(jobs_t.c.body).where(jobs_t.c.status.in_(["exported", "delivery_failed"]))):
            j = Job.model_validate_json(body)
            self.index_exported(j, rules.get(j.document_type or "", []))
        self.set_meta("duplicate_rules", sig)

    def already_exported(self, document_type: str, field: str, value: Any, scope_field: str | None, scope_value: Any,
                         exclude_job: str = "") -> bool:
        q = sa.select(exported_t.c.job_id).where(
            exported_t.c.document_type == document_type, exported_t.c.rule == rule_key(field, scope_field),
            exported_t.c.value == norm_key(value), exported_t.c.job_id != exclude_job)
        if scope_field:
            q = q.where(exported_t.c.scope == norm_key(scope_value))
        return self._one(q.limit(1)) is not None

    # ------------------------------------------------------------------ audit

    def event(self, job_id: str, actor: str, action: str, detail: Any = None) -> None:
        with self._write() as c:
            c.execute(events_t.insert().values(
                job_id=job_id, at=utcnow().isoformat(), actor=actor, action=action,
                detail=json.dumps(detail, default=str) if detail else None))

    def events(self, job_id: str) -> list[dict]:
        return [{"at": r.at, "actor": r.actor, "action": r.action, "detail": json.loads(r.detail) if r.detail else None}
                for r in self._all(sa.select(events_t).where(events_t.c.job_id == job_id).order_by(events_t.c.at))]

    # ------------------------------------------------------------------ upload queue

    def enqueue(self, body: dict[str, Any]) -> str:
        pid = new_id()
        with self._write() as c:
            c.execute(packets_t.insert().values(id=pid, status="queued", created_at=utcnow().isoformat(),
                                                lease_until="", attempts=0, error=None, body=json.dumps(body)))
        return pid

    def claim_packet(self, lease_minutes: int = 30, max_attempts: int = 3) -> dict[str, Any] | None:
        """Take the oldest waiting packet. Safe with several workers or processes."""
        now = utcnow()
        waiting = sa.or_(packets_t.c.status == "queued",
                         sa.and_(packets_t.c.status == "processing", packets_t.c.lease_until < now.isoformat()))
        for r in self._all(sa.select(packets_t).where(waiting).order_by(packets_t.c.created_at).limit(10)):
            if r.attempts >= max_attempts:
                self.finish_packet(r.id, "Processing stopped unexpectedly several times. Upload the file again.")
                again = self.get(json.loads(r.body).get("job_id") or "")
                if again and again.status == "processing":  # give the document back to the person who asked
                    again.end_reread("Reading stopped unexpectedly several times")
                    self.save(again)
                continue
            with self._write() as c:
                got = c.execute(packets_t.update().where(
                    packets_t.c.id == r.id, packets_t.c.status == r.status, packets_t.c.attempts == r.attempts,
                ).values(status="processing", attempts=r.attempts + 1,
                         lease_until=(now + timedelta(minutes=lease_minutes)).isoformat())).rowcount
            if got:
                return {"id": r.id, "attempts": r.attempts + 1, **json.loads(r.body)}
        return None

    def requeue_interrupted(self) -> None:
        """At start-up of a single-process install every 'processing' packet was cut off."""
        with self._write() as c:
            c.execute(packets_t.update().where(packets_t.c.status == "processing").values(status="queued"))

    def finish_packet(self, pid: str, error: str | None = None) -> None:
        with self._write() as c:
            c.execute(packets_t.update().where(packets_t.c.id == pid).values(
                status="failed" if error else "done", error=error, lease_until=""))

    def packet(self, pid: str) -> dict[str, Any] | None:
        r = self._one(sa.select(packets_t).where(packets_t.c.id == pid))
        return {**json.loads(r.body), "id": r.id, "status": r.status, "error": r.error, "created_at": r.created_at} if r else None

    def open_packets(self) -> list[dict[str, Any]]:
        q = sa.select(packets_t).where(packets_t.c.status.in_(["queued", "processing"])).order_by(packets_t.c.created_at)
        return [{"id": r.id, "status": r.status, "created_at": r.created_at,
                 "again": "job_id" in json.loads(r.body), "files": [a["filename"] for a in json.loads(r.body)["attachments"]]} for r in self._all(q)]

    # ------------------------------------------------------------------ learned matches

    def learn(self, matcher: str, field: str, value: str, scope: str, body: dict[str, Any]) -> str:
        lid = new_id()
        with self._write() as c:
            c.execute(learned_t.update().where(  # a newer decision replaces the older one
                learned_t.c.matcher == matcher, learned_t.c.field == field, learned_t.c.value == value,
                learned_t.c.scope == scope).values(active=0))
            c.execute(learned_t.insert().values(id=lid, matcher=matcher, field=field, value=value, scope=scope,
                                                body=json.dumps(body, default=str), created_at=utcnow().isoformat(),
                                                active=1, uses=0))
        return lid

    def find_learned(self, matcher: str, field: str, value: str, scope: str) -> dict[str, Any] | None:
        r = self._one(sa.select(learned_t).where(
            learned_t.c.matcher == matcher, learned_t.c.field == field, learned_t.c.value == value,
            learned_t.c.scope == scope, learned_t.c.active == 1).limit(1))
        return {**json.loads(r.body), "id": r.id} if r else None

    def used_learned(self, lid: str) -> None:
        with self._write() as c:
            c.execute(learned_t.update().where(learned_t.c.id == lid).values(uses=learned_t.c.uses + 1))

    def list_learned(self) -> list[dict[str, Any]]:
        q = sa.select(learned_t).where(learned_t.c.active == 1).order_by(learned_t.c.created_at.desc())
        return [{**json.loads(r.body), "id": r.id, "matcher": r.matcher, "field": r.field, "scope": r.scope,
                 "created_at": r.created_at, "uses": r.uses} for r in self._all(q)]

    def forget(self, lid: str) -> bool:
        with self._write() as c:
            return c.execute(learned_t.update().where(learned_t.c.id == lid, learned_t.c.active == 1)
                             .values(active=0)).rowcount > 0

    # ------------------------------------------------------------------ people and keys

    def add_user(self, email: str, name: str, role: str, password_hash: str | None) -> dict[str, Any]:
        u = dict(id=new_id(), email=email.strip().lower(), name=name, role=role, password_hash=password_hash,
                 active=1, created_at=utcnow().isoformat(), last_login=None)
        with self._write() as c:
            c.execute(users_t.insert().values(**u))
        return u

    def user_by_email(self, email: str) -> dict[str, Any] | None:
        r = self._one(sa.select(users_t).where(users_t.c.email == email.strip().lower()))
        return _row(r) if r else None

    def user(self, uid: str) -> dict[str, Any] | None:
        r = self._one(sa.select(users_t).where(users_t.c.id == uid))
        return _row(r) if r else None

    def users(self) -> list[dict[str, Any]]:
        return [_row(r) for r in self._all(sa.select(users_t).order_by(users_t.c.email))]

    def update_user(self, uid: str, **values: Any) -> None:
        with self._write() as c:
            c.execute(users_t.update().where(users_t.c.id == uid).values(**values))
            if values.get("active") == 0 or "password_hash" in values:
                c.execute(sessions_t.delete().where(sessions_t.c.user_id == uid))

    def add_session(self, token_hash: str, uid: str, expires_at: datetime) -> None:
        with self._write() as c:
            c.execute(sessions_t.delete().where(sessions_t.c.expires_at < utcnow().isoformat()))
            c.execute(sessions_t.insert().values(token_hash=token_hash, user_id=uid, expires_at=expires_at.isoformat()))
            c.execute(users_t.update().where(users_t.c.id == uid).values(last_login=utcnow().isoformat()))

    def session_user(self, token_hash: str) -> dict[str, Any] | None:
        r = self._one(sa.select(users_t).join(sessions_t, sessions_t.c.user_id == users_t.c.id).where(
            sessions_t.c.token_hash == token_hash, sessions_t.c.expires_at > utcnow().isoformat(), users_t.c.active == 1))
        return _row(r) if r else None

    def drop_session(self, token_hash: str) -> None:
        with self._write() as c:
            c.execute(sessions_t.delete().where(sessions_t.c.token_hash == token_hash))

    def add_api_key(self, name: str, key_hash: str, role: str, created_by: str) -> str:
        kid = new_id()
        with self._write() as c:
            c.execute(api_keys_t.insert().values(id=kid, name=name, key_hash=key_hash, role=role, created_by=created_by,
                                                 created_at=utcnow().isoformat(), last_used=None, active=1))
        return kid

    def api_key(self, key_hash: str) -> dict[str, Any] | None:
        r = self._one(sa.select(api_keys_t).where(api_keys_t.c.key_hash == key_hash, api_keys_t.c.active == 1))
        if not r:
            return None
        now = utcnow()
        if not r.last_used or r.last_used < (now - timedelta(minutes=5)).isoformat():
            with self._write() as c:
                c.execute(api_keys_t.update().where(api_keys_t.c.id == r.id).values(last_used=now.isoformat()))
        return _row(r)

    def api_keys(self) -> list[dict[str, Any]]:
        q = sa.select(api_keys_t).where(api_keys_t.c.active == 1).order_by(api_keys_t.c.created_at)
        return [{k: v for k, v in _row(r).items() if k != "key_hash"} for r in self._all(q)]

    def revoke_api_key(self, kid: str) -> bool:
        with self._write() as c:
            return c.execute(api_keys_t.update().where(api_keys_t.c.id == kid).values(active=0)).rowcount > 0

    # ------------------------------------------------------------------ retention

    def purge(self, documents_before: datetime | None, data_before: datetime | None) -> dict[str, int]:
        """Delete what the retention policy says to delete. Work still waiting for a person is kept."""
        waiting = ["received", "processing", "needs_review", "delivery_failed"]
        out = {"files": 0, "jobs_cleared": 0, "jobs_deleted": 0}
        keep = {r[0] for r in self._all(sa.select(jobs_t.c.sha256).where(jobs_t.c.status.in_(waiting)))}
        for r in self._all(sa.select(packets_t.c.body).where(packets_t.c.status.in_(["queued", "processing"]))):
            keep |= {a["sha256"] for a in json.loads(r[0])["attachments"]}
        if documents_before is not None:
            cutoff = documents_before.isoformat()
            keep |= {r[0] for r in self._all(sa.select(jobs_t.c.sha256).where(jobs_t.c.updated_at >= cutoff))}
            old = sa.select(jobs_t.c.body).where(jobs_t.c.updated_at < cutoff, jobs_t.c.status.not_in(waiting))
            for (body,) in self._all(old):
                j = Job.model_validate_json(body)
                if j.meta.get("documents_deleted_at"):
                    continue
                j.meta.pop("email_body", None)
                j.meta["documents_deleted_at"] = utcnow().isoformat()
                with self._write() as c:  # keep updated_at, so data retention still counts from the last real change
                    c.execute(jobs_t.update().where(jobs_t.c.id == j.id).values(body=j.model_dump_json()))
                self.event(j.id, "retention", "original_deleted")
                out["jobs_cleared"] += 1
            for f in self.files.iterdir():
                if f.name.split(".")[0] not in keep and f.stat().st_mtime < documents_before.timestamp():
                    f.unlink()
                    out["files"] += 1
            with self._write() as c:
                c.execute(packets_t.delete().where(packets_t.c.status.in_(["done", "failed"]),
                                                   packets_t.c.created_at < cutoff))
        if data_before is not None:
            cutoff = data_before.isoformat()
            ids = [r[0] for r in self._all(sa.select(jobs_t.c.id).where(
                jobs_t.c.updated_at < cutoff, jobs_t.c.status.not_in(waiting)))]
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                with self._write() as c:
                    c.execute(events_t.delete().where(events_t.c.job_id.in_(part)))
                    c.execute(jobs_t.delete().where(jobs_t.c.id.in_(part)))
            out["jobs_deleted"] = len(ids)
        return out
