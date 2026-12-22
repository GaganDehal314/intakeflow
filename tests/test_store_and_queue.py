"""Storage, the upload queue, crash recovery and retention, on SQLite and (when available) Postgres."""

from __future__ import annotations

import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
import sqlalchemy as sa
from conftest import make_pipeline, summit_order, text_pdf

from intakeflow.llm import LLMError
from intakeflow.models import Job, utcnow
from intakeflow.store import JobStore

PG = os.environ.get("INTAKEFLOW_TEST_POSTGRES")  # postgresql+psycopg://...
if PG:  # tests run in parallel, so each worker gets a schema of its own
    SCHEMA = f"test_{os.environ.get('PYTEST_XDIST_WORKER', 'main')}"
    PG = sa.make_url(PG).update_query_dict({"options": f"-csearch_path={SCHEMA}"}).render_as_string(hide_password=False)
TEXT = "a page with enough words on it to count as a text layer"


@pytest.fixture(params=["sqlite", "postgres"])
def store(request, tmp_path) -> JobStore:
    if request.param == "postgres":
        if not PG:
            pytest.skip("INTAKEFLOW_TEST_POSTGRES is not set")
        eng = sa.create_engine(PG)
        with eng.begin() as c:
            c.execute(sa.text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
            c.execute(sa.text(f"CREATE SCHEMA {SCHEMA}"))
        eng.dispose()
        return JobStore(tmp_path, PG)
    return JobStore(tmp_path)


def test_servers_that_start_together_share_one_setup(store, tmp_path):
    if store.is_sqlite:
        pytest.skip("several servers need Postgres")
    with store.engine.begin() as c:
        c.execute(sa.text(f"DROP SCHEMA {SCHEMA} CASCADE"))
        c.execute(sa.text(f"CREATE SCHEMA {SCHEMA}"))
    with ThreadPoolExecutor(6) as pool:
        stores = list(pool.map(lambda _: JobStore(tmp_path, PG), range(6)))
    stores[0].enqueue({"attachments": []})
    assert stores[5].claim_packet()


def test_jobs_search_and_counts(store):
    for i in range(5):
        store.save(Job(tenant="t", source="s", message_id=str(i), subject=f"Order 100%_{i}", sender="a@b.com", packet_id="p",
                       status="exported" if i % 2 else "needs_review", document_type="po"))
    assert store.counts() == {"exported": 2, "needs_review": 3}
    assert [j.message_id for j in store.list(search="100%_3")] == ["3"]  # % and _ are ordinary characters
    assert store.total("needs_review") == 3 and len(store.list("needs_review,exported", limit=2, offset=4)) == 1
    assert len(store.packet_jobs("p")) == 5


def test_each_packet_is_claimed_once(store):
    ids = {store.enqueue({"attachments": []}) for _ in range(20)}
    with ThreadPoolExecutor(8) as pool:
        got = [p["id"] for p in pool.map(lambda _: store.claim_packet(), range(40)) if p]
    while p := store.claim_packet():
        got.append(p["id"])
    assert sorted(got) == sorted(ids)


def test_a_packet_that_keeps_crashing_is_given_up(store):
    pid = store.enqueue({"attachments": []})
    for _ in range(3):
        assert store.claim_packet()["id"] == pid
        store.requeue_interrupted()
    assert store.claim_packet() is None
    assert store.packet(pid)["status"] == "failed"


def test_learning_replace_and_forget(store):
    store.learn("item", "line.x", "ABC", "C1", {"row": {"item": 1}})
    second = store.learn("item", "line.x", "ABC", "C1", {"row": {"item": 2}})
    assert store.find_learned("item", "line.x", "ABC", "C1")["row"] == {"item": 2}
    assert store.find_learned("item", "line.x", "ABC", "C2") is None
    assert len(store.list_learned()) == 1
    assert store.forget(second) and not store.forget(second)
    assert store.find_learned("item", "line.x", "ABC", "C1") is None


def test_people_sessions_and_keys(store):
    u = store.add_user("Ana@X.com ", "Ana", "admin", "h")
    assert store.user_by_email("ana@x.com")["id"] == u["id"]
    store.add_session("tok", u["id"], utcnow() + timedelta(hours=1))
    store.add_session("old", u["id"], utcnow() - timedelta(seconds=1))
    assert store.session_user("tok")["email"] == "ana@x.com" and store.session_user("old") is None
    store.update_user(u["id"], active=0)
    assert store.session_user("tok") is None
    kid = store.add_api_key("erp", "hash", "viewer", "ana")
    assert store.api_key("hash")["name"] == "erp" and "key_hash" not in store.api_keys()[0]
    assert store.revoke_api_key(kid) and store.api_key("hash") is None


def test_a_v01_database_is_upgraded(tmp_path):
    job = Job(tenant="t", source="s", message_id="1", status="exported")
    db = sqlite3.connect(tmp_path / "jobs.db")
    db.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, tenant TEXT, source TEXT, message_id TEXT, sha256 TEXT, status TEXT, "
               "document_type TEXT, created_at TEXT, updated_at TEXT, body TEXT)")
    db.execute("CREATE TABLE events (job_id TEXT, at TEXT, actor TEXT, action TEXT, detail TEXT)")
    db.execute("INSERT INTO jobs (id, status, created_at, updated_at, body) VALUES (?,?,?,?,?)",
               (job.id, "exported", job.created_at.isoformat(), job.updated_at.isoformat(), job.model_dump_json()))
    db.commit()
    db.close()
    s = JobStore(tmp_path)
    assert s.get(job.id).status == "exported"
    s.save(job)
    assert s.list(search="") and s.counts() == {"exported": 1}


# ---------------------------------------------------------------- the pipeline on top of it


def test_upload_queue_end_to_end(tmp_path, script):
    summit_order(script)
    p = make_pipeline(tmp_path, "purchase_order", script)
    pid = p.enqueue_files([("po.pdf", text_pdf(TEXT))], sender="jake@summithw.com")
    assert p.jobs.packet(pid)["status"] == "queued"
    assert p.process_next() and not p.process_next()
    assert p.jobs.packet(pid)["status"] == "done"
    [job] = p.jobs.packet_jobs(pid)
    assert job.status == "exported"

    again = p.enqueue_files([("po.pdf", text_pdf(TEXT))])
    p.process_next()
    if p.jobs.packet(again)["error"]:  # reportlab stamps a time, so the bytes may differ between two calls
        assert job.id in p.jobs.packet(again)["error"]


def test_interrupted_work_is_picked_up_again(tmp_path, script):
    summit_order(script)
    p = make_pipeline(tmp_path, "purchase_order", script)
    pid = p.enqueue_files([("po.pdf", text_pdf(TEXT))], sender="jake@summithw.com")
    p.jobs.claim_packet()  # a worker took it ...
    half = Job(tenant="t", source="upload", message_id=pid, packet_id=pid, status="processing", sha256=p.jobs.packet(pid)["attachments"][0]["sha256"])
    p.jobs.save(half)  # ... and died half way
    p.jobs.requeue_interrupted()
    p.jobs.fail_stale()
    assert p.process_next()
    [job] = p.jobs.packet_jobs(pid)
    assert job.status == "exported" and job.id != half.id


def test_temporary_model_failure_is_retried_by_itself(tmp_path, script):
    summit_order(script)
    p = make_pipeline(tmp_path, "purchase_order", script)
    script.fail = LLMError("overloaded", retryable=True)
    p.enqueue_files([("po.pdf", text_pdf(TEXT))], sender="jake@summithw.com")
    p.process_next()
    [job] = p.jobs.list("failed")
    script.fail = None
    assert p.retry_due(utcnow()) == 0  # not yet
    assert p.retry_due(utcnow() + timedelta(minutes=3)) == 1
    assert p.jobs.get(job.id).status == "exported"


def test_other_failures_wait_for_a_person(tmp_path, script):
    summit_order(script)
    p = make_pipeline(tmp_path, "purchase_order", script)
    script.fail = LLMError("refused")
    p.enqueue_files([("po.pdf", text_pdf(TEXT))])
    p.process_next()
    script.fail = None
    assert p.retry_due(utcnow() + timedelta(days=2)) == 0


def test_retention_deletes_finished_work_only(tmp_path, script):
    summit_order(script)
    summit_order(script, "S-2", unit_price=99.0)  # held: wrong price
    p = make_pipeline(tmp_path, "purchase_order", script, lambda c: c["storage"].update(keep_documents_days=30, keep_data_days=60))
    p.enqueue_files([("a.pdf", text_pdf(TEXT + " one"))], sender="jake@summithw.com")
    p.enqueue_files([("b.pdf", text_pdf(TEXT + " two"))], sender="jake@summithw.com")
    p.process_next()
    p.process_next()
    [done], [held] = p.jobs.list("exported"), p.jobs.list("needs_review")

    def age(days: int):
        for f in p.jobs.files.iterdir():
            t = (utcnow() - timedelta(days=days)).timestamp()
            os.utime(f, (t, t))
        return utcnow() + timedelta(days=days)

    p.cleanup(utcnow() + timedelta(days=5))
    assert p.jobs.load_file(done.sha256)
    p.cleanup(age(31))
    assert p.jobs.load_file(done.sha256) is None and p.jobs.load_file(held.sha256)
    kept = p.jobs.get(done.id)
    assert kept.document and "email_body" not in kept.meta
    p.cleanup(age(61))
    assert p.jobs.get(done.id) is None and p.jobs.get(held.id)
    # the number is still remembered, so the same order cannot come in twice
    assert p.jobs.already_exported("purchase_order", "header.po_number", "S-1", "resolved.customer_id", "C10112", "")
