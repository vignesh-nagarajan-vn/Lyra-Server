import asyncio
import time

import pytest

from lyrad.scheduler import Lane, Scheduler
from lyrad.store import Store

pytestmark = pytest.mark.anyio


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "lyra.db")


def test_jobs_roundtrip_and_priority(store):
    a = store.add_job("bg", "background", "ask", {"n": 1})
    b = store.add_job("friend", "friends", "ask", {"n": 2})
    c = store.add_job("v", "owner", "ask", {"n": 3})
    order = [j["id"] for j in store.queued_jobs({"owner": 0, "friends": 1, "background": 2})]
    assert order == [c, b, a]
    store.update_job(c, state="done", result={"x": 1}, finished=time.time() - 3600)
    assert store.get_job(c)["result"] == {"x": 1}
    assert store.purge_jobs(time.time() - 60) == 1 and store.get_job(c) is None


def test_reviews_notes_chunks_kv(store):
    store.add_review("o/r", "commit", "main", "abc", "t", "fine", [{"issue": "x"}])
    assert store.has_review("o/r", "commit", "main", "abc")
    assert store.list_reviews("o/r")[0]["findings"] == [{"issue": "x"}]
    store.put_note("a.md", "h1", "sum", ["k"])
    assert store.note_hash("a.md") == "h1"
    store.replace_chunks("notes", "a.md", [(0, "hello", [0.5, 0.5])])
    store.replace_chunks("notes", "a.md", [(0, "hello again", [1.0, 0.0])])
    rows = store.corpus_chunks("notes")
    assert len(rows) == 1 and rows[0]["vec"] == [1.0, 0.0]
    store.delete_note("a.md")
    assert not store.has_corpus("notes")
    store.kv_set("k", {"a": [1]})
    assert store.kv_get("k") == {"a": [1]} and store.kv_get("missing", 5) == 5
    store.kv_set("index:repo:abc", 1)
    store.kv_set("index:repo_x", 2)  # "_" must not act as a LIKE wildcard
    assert store.kv_keys("index:repo:") == ["index:repo:abc"]
    store.kv_delete("index:repo:abc")
    assert store.kv_get("index:repo:abc") is None


def test_job_keys_live_until_the_job_ends(store):
    a = store.add_job("v", "owner", "task", {})
    b = store.add_job("v", "owner", "task", {})
    store.set_job_key(a, "sk-a")
    store.set_job_key(b, "sk-b")
    store.update_job(a, state="running")
    assert store.requeue_running() == 1 and store.job_key(a) == "sk-a"  # survives a restart
    store.update_job(a, state="done", finished=time.time())
    assert store.job_key(a) is None and store.job_key(b) == "sk-b"
    store.update_job(b, state="cancelled", finished=time.time())
    assert store.job_key(b) is None


async def test_lane_serves_by_class_then_arrival():
    lane = Lane("main", 1)
    order = []
    await lane.acquire("owner")  # hold the only slot

    async def user(name, cls):
        async with lane.slot(cls):
            order.append(name)

    tasks = [asyncio.create_task(user(n, c)) for n, c in
             [("bg1", "background"), ("fr1", "friends"), ("own1", "owner"), ("fr2", "friends")]]
    await asyncio.sleep(0)
    assert lane.waiting == 4
    lane.release()
    await asyncio.gather(*tasks)
    assert order == ["own1", "fr1", "fr2", "bg1"]
    assert lane.in_use == 0


async def test_lane_cancelled_waiter_does_not_leak():
    lane = Lane("bulk", 1)
    await lane.acquire("owner")
    t = asyncio.create_task(lane.acquire("friends"))
    await asyncio.sleep(0)
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    lane.release()
    assert lane.in_use == 0
    await lane.acquire("owner")
    assert lane.in_use == 1


async def test_scheduler_runs_fails_and_requeues(store):
    async def ok(ctx):
        ctx.progress(0.5, "half")
        return {"echo": ctx.job["payload"]["v"]}

    async def bad(ctx):
        raise RuntimeError("boom")

    async def slow(ctx):
        await asyncio.sleep(10)

    s = Scheduler(store, {"ok": ok, "bad": bad, "slow": slow})
    runner = asyncio.create_task(s.run())
    j1 = s.submit("v", "owner", "ok", {"v": 7})
    j2 = s.submit("v", "owner", "bad", {})
    assert (await s.wait(j1))["result"] == {"echo": 7}
    failed = await s.wait(j2)
    assert failed["state"] == "failed" and "boom" in failed["error"]
    j3 = s.submit("v", "owner", "slow", {})
    while store.get_job(j3)["state"] != "running":
        await asyncio.sleep(0.01)
    await s.stop()
    runner.cancel()
    assert store.get_job(j3)["state"] == "queued"
    with pytest.raises(ValueError):
        s.submit("v", "owner", "nope", {})


async def test_scheduler_cancel(store):
    async def slow(ctx):
        await asyncio.sleep(10)

    s = Scheduler(store, {"slow": slow})
    runner = asyncio.create_task(s.run())
    j = s.submit("v", "owner", "slow", {})
    while store.get_job(j)["state"] != "running":
        await asyncio.sleep(0.01)
    assert s.cancel(j)
    assert (await s.wait(j))["state"] == "cancelled"
    await s.stop()
    runner.cancel()
