import asyncio
import json
import os
import subprocess

import pytest

from lyrad.auth import Caller
from lyrad.hw import PowerController
from lyrad.providers import MockProvider
from lyrad.repos import RepoManager
from lyrad.sandbox import LocalRunner, Sandbox
from lyrad.store import Store
from lyrad.tools import Lyra, ToolError

pytestmark = pytest.mark.anyio

OWNER = Caller("vignesh", "owner", "sk-owner")
FRIEND = Caller("krish", "friends", "sk-friend")
SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}


def make_lyra(tmp_path, example_cfg, sysfs=None, replies=None):
    provider = MockProvider(replies)
    power = PowerController(example_cfg.power, example_cfg.fans, sysfs) if sysfs else None
    lyra = Lyra(example_cfg, provider, Store(tmp_path / "lyra.db"),
                Sandbox(example_cfg.sandbox, tmp_path / "scratch", LocalRunner()),
                RepoManager(tmp_path / "repos", allow_local=True), power, "sk-bg")
    return lyra, provider


def git_repo(path):
    path.mkdir(parents=True)
    (path / "src").mkdir()
    (path / "src" / "cache.py").write_text("def put_cached(key, ttl=900):\n    pass\n")
    (path / "README.md").write_text("# Demo\nA tiny repo about caching and ttl values.\n")
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "init"]):
        subprocess.run(["git", *args], cwd=path, check=True, env=env)
    return path


@pytest.fixture
def lyra_env(tmp_path, example_cfg):
    return make_lyra(tmp_path, example_cfg)


async def run_scheduler(lyra):
    task = asyncio.create_task(lyra.scheduler.run())
    return task


async def test_ask_text_schema_and_lanes(lyra_env):
    lyra, provider = lyra_env
    r = await lyra.ask(OWNER, "hello")
    assert r["answer"].startswith("mock answer") and r["model"] == "lyra-main"
    assert provider.calls[-1]["key"] == "sk-owner"
    r = await lyra.ask(FRIEND, "count", schema=SCHEMA, fast=True)
    assert r["answer"] == {"n": 0} and r["model"] == "lyra-bulk"
    with pytest.raises(ToolError, match="invalid schema"):
        await lyra.ask(OWNER, "x", schema={"type": "nope"})


async def test_submit_result_and_ownership(lyra_env):
    lyra, provider = lyra_env
    runner = await run_scheduler(lyra)
    j = lyra.submit(FRIEND, "summarize", inputs="some text", schema=SCHEMA)["job_id"]
    await lyra.scheduler.wait(j)
    assert lyra.result(FRIEND, j)["result"]["output"] == {"n": 0}
    assert provider.calls[-1]["key"] == "sk-friend"  # caller's key reached the model
    assert lyra.status(OWNER, j)["state"] == "done"  # owner sees every job
    with pytest.raises(ToolError, match="no job"):
        lyra.status(Caller("someone", "friends", None), j)
    await lyra.scheduler.stop()
    runner.cancel()


async def test_map_runs_on_bulk_in_order(lyra_env):
    lyra, provider = lyra_env
    runner = await run_scheduler(lyra)
    j = lyra.map(OWNER, "Classify: {item}", ["a", {"b": 1}, "c"], SCHEMA)["job_id"]
    job = await lyra.scheduler.wait(j)
    res = job["result"]["results"]
    assert [r["index"] for r in res] == [0, 1, 2] and job["result"]["errors"] == 0
    assert any('{"b": 1}' in c["messages"][-1]["content"] for c in provider.calls)
    assert all(c["model"] == "lyra-bulk" for c in provider.calls)
    with pytest.raises(ToolError):
        lyra.map(OWNER, "no placeholder", ["a"])
    await lyra.scheduler.stop()
    runner.cancel()


async def test_permissions(lyra_env):
    lyra, _ = lyra_env
    with pytest.raises(ToolError, match="run"):
        await lyra.run(FRIEND, code="print(1)")
    with pytest.raises(ToolError, match="execute"):
        lyra.submit(FRIEND, "t", execute=True)
    with pytest.raises(ToolError, match="reviews"):
        lyra.reviews(FRIEND)
    with pytest.raises(ToolError, match="notes"):
        await lyra.search(FRIEND, "q", "notes")


async def test_run_code(lyra_env):
    lyra, _ = lyra_env
    r = await lyra.run(OWNER, code="import os\nprint(6 * 7)\n"
                                    "open('out/r.txt', 'w').write('hi')\n")
    assert r["exit_code"] == 0 and r["stdout"].strip() == "42"
    assert r["files"] == [{"name": "r.txt", "bytes": 2, "text": "hi"}]


async def test_execute_loop(lyra_env):
    lyra, _ = lyra_env
    step1 = {"thought": "compute", "done": False, "code": "print(sum(range(10)))", "answer": ""}
    step2 = {"thought": "got it", "done": True, "code": "", "answer": "The sum is 45."}
    lyra.provider.replies = [json.dumps(step1), json.dumps(step2)]
    runner = await run_scheduler(lyra)
    j = lyra.submit(OWNER, "Sum 0..9", execute=True)["job_id"]
    job = await lyra.scheduler.wait(j)
    assert job["state"] == "done", job["error"]
    assert job["result"]["answer"] == "The sum is 45."
    assert job["result"]["runs"][0]["stdout"].strip() == "45"
    feedback = lyra.provider.calls[-1]["messages"][-1]["content"]
    assert "Exit code 0" in feedback and "45" in feedback
    await lyra.scheduler.stop()
    runner.cancel()


async def test_repo_ask(lyra_env, tmp_path):
    lyra, provider = lyra_env
    src = git_repo(tmp_path / "src-repo")
    r = await lyra.repo(OWNER, str(src), "main")
    assert set(r["files"]) == {"README.md", "src/cache.py"} and len(r["sha"]) == 40
    await lyra.ask(OWNER, "What is the ttl?", repo=r["handle"], paths=["src/*.py"])
    sent = provider.calls[-1]["messages"][-1]["content"]
    assert "def put_cached" in sent and "# Demo" not in sent
    with pytest.raises(ToolError):  # handles belong to their creator
        await lyra.ask(FRIEND, "x", repo=r["handle"])
    with pytest.raises(ToolError, match="github.com"):
        await lyra.repo(OWNER, "file:///etc")


@pytest.mark.parametrize("mode", ["dgpu", "sgpu"])
async def test_repo_search_indexes_in_a_job(tmp_path, example_cfg, mode):
    example_cfg.gpus.mode = mode
    lyra, provider = make_lyra(tmp_path, example_cfg)
    r = await lyra.repo(OWNER, str(git_repo(tmp_path / "src-repo")), "main")
    first = await lyra.search(OWNER, "caching ttl values", r["handle"], k=2)
    assert first["state"] == "indexing" and first["results"] == []
    assert not any("embed" in c for c in provider.calls)  # nothing embedded inside the call
    again = await lyra.search(OWNER, "caching ttl values", r["handle"])
    assert again["job_id"] == first["job_id"]  # one index job per commit
    runner = await run_scheduler(lyra)
    job = await lyra.scheduler.wait(first["job_id"])
    assert job["state"] == "done", job["error"]
    assert job["result"]["files"] == 2 and not job["result"]["truncated"]
    assert lyra.status(OWNER, first["job_id"])["state"] == "done"
    assert all(c["key"] == "sk-owner" for c in provider.calls if "embed" in c)
    ready = await lyra.search(OWNER, "caching ttl values", r["handle"], k=2)
    assert ready["state"] == "ready"
    assert ready["results"][0]["source"] in ("README.md", "src/cache.py")
    with pytest.raises(ToolError, match="repo handles"):
        await lyra.search(FRIEND, "x", r["handle"])
    await lyra.scheduler.stop()
    runner.cancel()


async def test_repo_search_reindexes_a_new_commit(lyra_env, tmp_path):
    lyra, _ = lyra_env
    lyra.repos.reuse_seconds = 0
    src = git_repo(tmp_path / "src-repo")
    r = await lyra.repo(OWNER, str(src), "main")
    runner = await run_scheduler(lyra)
    await lyra.scheduler.wait((await lyra.search(OWNER, "q", r["handle"]))["job_id"])
    assert (await lyra.search(OWNER, "q", r["handle"]))["state"] == "ready"
    (src / "NEW.md").write_text("dijkstra\n")
    subprocess.run(["git", "add", "NEW.md"], cwd=src, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit",
                    "-qm", "add"], cwd=src, check=True)
    r2 = await lyra.repo(OWNER, str(src), "main")
    assert r2["handle"] == r["handle"] and r2["sha"] != r["sha"]
    redo = await lyra.search(OWNER, "dijkstra", r["handle"])
    assert redo["state"] == "indexing"
    job = await lyra.scheduler.wait(redo["job_id"])
    assert job["result"]["files"] == 3
    await lyra.scheduler.stop()
    runner.cancel()


async def test_concurrent_clones_of_one_ref(lyra_env, tmp_path):
    lyra, _ = lyra_env
    src = str(git_repo(tmp_path / "src-repo"))
    a, b = await asyncio.gather(lyra.repo(OWNER, src, "main"), lyra.repo(OWNER, src, "main"))
    assert a["handle"] == b["handle"] and a["sha"] == b["sha"]
    assert [p.name for p in lyra.repos.root.iterdir()] == [a["handle"]]  # no temp dirs left
    assert lyra.repos.files(a["handle"], OWNER.name) ==["README.md", "src/cache.py"]


async def test_job_keeps_callers_key_across_restart(tmp_path, example_cfg):
    lyra, _ = make_lyra(tmp_path, example_cfg)
    j = lyra.submit(FRIEND, "summarize", inputs="text")["job_id"]
    lyra.store.update_job(j, state="running")  # lyrad stopped mid-job
    lyra.store._db.close()
    lyra2, provider2 = make_lyra(tmp_path, example_cfg)  # same database: a restart
    runner = await run_scheduler(lyra2)
    job = await lyra2.scheduler.wait(j)
    assert job["state"] == "done" and provider2.calls[-1]["key"] == "sk-friend"
    assert lyra2.store.job_key(j) is None  # gone once the job ends
    await lyra2.scheduler.stop()
    runner.cancel()


async def test_health(tmp_path, example_cfg, sysfs):
    lyra, _ = make_lyra(tmp_path, example_cfg, sysfs)
    lyra.power.tick()
    h = lyra.health()
    assert h["lanes"]["bulk"]["capacity"] == 4
    assert h["power"]["gpus"][0]["pci"] == "0000:03:00.0"
    assert h["models"]["gpu1"]["ctx_per_slot"] == 16384


async def test_sgpu_bulk_shares_gpu0(tmp_path, example_cfg, sysfs):
    example_cfg.gpus.mode = "sgpu"
    lyra, provider = make_lyra(tmp_path, example_cfg, sysfs)
    assert lyra.lanes["bulk"] is lyra.lanes["main"] and lyra.models["bulk"] == "lyra-main"
    r = await lyra.ask(FRIEND, "count", schema=SCHEMA, fast=True)
    assert r["model"] == "lyra-main" and provider.calls[-1]["model"] == "lyra-main"
    runner = await run_scheduler(lyra)
    j = lyra.map(OWNER, "Classify: {item}", ["a", "b", "c"], SCHEMA)["job_id"]
    job = await lyra.scheduler.wait(j)
    assert job["result"]["errors"] == 0 and job["result"]["model"] == "lyra-main"
    await lyra.scheduler.stop()
    runner.cancel()
    h = lyra.health()
    assert h["gpu_mode"] == "sgpu" and set(h["lanes"]) == {"main+bulk", "embed"}
    assert h["lanes"]["main+bulk"]["capacity"] == 1 and "gpu1" not in h["models"]


async def test_health_dgpu_lanes(tmp_path, example_cfg):
    lyra, _ = make_lyra(tmp_path, example_cfg)
    h = lyra.health()
    assert h["gpu_mode"] == "dgpu" and set(h["lanes"]) == {"main", "bulk", "embed"}
    assert h["lanes"]["bulk"]["model"] == "lyra-bulk"
