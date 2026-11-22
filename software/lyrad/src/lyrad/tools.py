"""The Lyra service object: model lanes, jobs, and every MCP tool's logic.

server.py only adapts these methods to MCP; tests call them directly.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from typing import Any

import jsonschema

from .auth import Caller
from .config import LyraConfig
from .hw import PowerController
from .prompts import SYSTEM
from .providers import Completion, Provider
from .repos import RepoError, RepoManager
from .sandbox import Sandbox
from .scheduler import CLASS_RANK, JobContext, Lane, Scheduler
from .search import SearchIndex
from .store import Store
from .structured import structured_chat

# Characters of repo or input context per request, leaving room for the answer.
CONTEXT_CHARS = {"main": 80_000, "bulk": 40_000}
MAX_MAP_ITEMS = 2000
# Text of a repo indexed for `search`, about 250K tokens: tens of minutes of CPU embedding at
# most, and it runs as a job, never inside a tool call.
REPO_INDEX_CHARS = 1_000_000

CODE_STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "done": {"type": "boolean"},
        "code": {"type": "string"},
        "answer": {"type": "string"},
    },
    "required": ["thought", "done", "code", "answer"],
    "additionalProperties": False,
}

EXECUTE_GUIDE = (
    "You can run Python 3.12 with numpy, pandas, scipy, scikit-learn, matplotlib and CPU "
    "PyTorch in a sandbox with no network. Read-only inputs: datasets at /data, the repo (if "
    "any) at /repo. Write any output files to /work/out. Reply with JSON. To run code, set "
    "done=false and put a complete script in `code`; you will see its output. When you know "
    "the answer, set done=true and put the final answer, with the key numbers, in `answer`."
)


class ToolError(ValueError):
    """A problem the caller can fix; its message goes back to them."""


class Lyra:
    def __init__(self, cfg: LyraConfig, provider: Provider, store: Store, sandbox: Sandbox,
                 repos: RepoManager, power: PowerController | None = None,
                 background_key: str | None = None):
        self.cfg = cfg
        self.provider = provider
        self.store = store
        self.sandbox = sandbox
        self.repos = repos
        self.power = power
        main = Lane("main", cfg.gpu0.slots)
        # sgpu: one card, so bulk work queues on GPU 0's lane and model.
        bulk = main if cfg.single else Lane("bulk", cfg.gpu1.slots)
        self.lanes = {"main": main, "bulk": bulk, "embed": Lane("embed", cfg.embeddings.slots)}
        self.models = {k: s.alias for k, s in cfg.lane_servers.items()}
        self.context_chars = {**CONTEXT_CHARS, "bulk": CONTEXT_CHARS["main"]} if cfg.single \
            else dict(CONTEXT_CHARS)
        self.background = Caller("background", "background", background_key)
        self.scheduler = Scheduler(store, {"task": self._job_task, "map": self._job_map,
                                           "index": self._job_index}, cfg.jobs.max_running)
        self.search_index = SearchIndex(store)
        self.workflows: list = []  # RepoWatcher / NotesDigest, started by the server
        self.started = time.time()

    # model access, always through a lane

    async def chat(self, caller: Caller, lane: str, messages: list[dict],
                   max_tokens: int = 2048) -> Completion:
        async with self.lanes[lane].slot(caller.cls):
            return await self.provider.chat(self.models[lane], messages, key=caller.key,
                                            max_tokens=max_tokens)

    async def structured(self, caller: Caller, lane: str, messages: list[dict], schema: dict,
                         max_tokens: int = 2048) -> tuple[Any, Completion]:
        async with self.lanes[lane].slot(caller.cls):
            return await structured_chat(self.provider, self.models[lane], messages, schema,
                                         key=caller.key, max_tokens=max_tokens)

    async def embed(self, caller: Caller, texts: list[str]) -> list[list[float]]:
        async with self.lanes["embed"].slot(caller.cls):
            return await self.provider.embed(self.models["embed"], texts, key=caller.key)

    async def index(self, corpus: str, source: str, text: str, header: str,
                    caller: Caller) -> int:
        return await self.search_index.index(lambda t: self.embed(caller, t), corpus, source,
                                             text, header)

    # helpers

    @staticmethod
    def _check_schema(schema: dict | None) -> None:
        if schema is None:
            return
        try:
            jsonschema.Draft202012Validator.check_schema(schema)
        except jsonschema.SchemaError as e:
            raise ToolError(f"invalid schema: {e.message}") from e

    def _repo_context(self, caller: Caller, repo: str | None, paths: list[str] | None,
                      lane: str) -> str:
        if not repo:
            return ""
        try:
            files = self.repos.read(repo, caller.name, paths or ["*"], self.context_chars[lane])
        except RepoError as e:
            raise ToolError(str(e)) from e
        if not files:
            raise ToolError("no text files in the repo match those paths")
        return "\n\n".join(f"File `{p}`:\n```\n{t}\n```" for p, t in files)

    def _messages(self, prompt: str, *parts: str) -> list[dict]:
        body = "\n\n".join([prompt, *[p for p in parts if p]])
        return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": body}]

    def _own_job(self, caller: Caller, job_id: str) -> dict:
        job = self.store.get_job(job_id)
        if not job or (job["owner"] != caller.name and not caller.is_owner):
            raise ToolError(f"no job {job_id}")
        return job

    def _require(self, caller: Caller, allowed: list[str], what: str) -> None:
        if caller.cls not in allowed:
            raise ToolError(f"{what} is not available to your key")

    def _submit_job(self, caller: Caller, kind: str, payload: dict) -> str:
        job_id = self.scheduler.submit(caller.name, caller.cls, kind, payload)
        if caller.key:  # kept until the job ends, so a restart does not lose it
            self.store.set_job_key(job_id, caller.key)
        return job_id

    # tools

    async def ask(self, caller: Caller, prompt: str, context: str = "", repo: str | None = None,
                  paths: list[str] | None = None, schema: dict | None = None,
                  fast: bool = False) -> dict:
        self._check_schema(schema)
        lane = "bulk" if fast else "main"
        msgs = self._messages(prompt, context, self._repo_context(caller, repo, paths, lane))
        if schema:
            data, comp = await self.structured(caller, lane, msgs, schema)
            answer: Any = data
        else:
            comp = await self.chat(caller, lane, msgs)
            answer = comp.text
        return {"answer": answer, "model": self.models[lane], "tokens": comp.completion_tokens,
                "seconds": round(comp.seconds, 2)}

    def submit(self, caller: Caller, task: str, inputs: str = "", repo: str | None = None,
               paths: list[str] | None = None, schema: dict | None = None,
               execute: bool = False, fast: bool = False) -> dict:
        self._check_schema(schema)
        if execute:
            self._require(caller, self.cfg.sandbox.allowed_classes, "execute")
        if repo:
            self.repos.path(repo, caller.name)  # fail now, not inside the job
        payload = {"task": task, "inputs": inputs, "repo": repo, "paths": paths,
                   "schema": schema, "execute": execute, "fast": fast}
        job_id = self._submit_job(caller, "task", payload)
        return {"job_id": job_id, "state": "queued"}

    def map(self, caller: Caller, template: str, items: list[Any],
            schema: dict | None = None) -> dict:
        self._check_schema(schema)
        if "{item}" not in template:
            raise ToolError("template must contain {item}")
        if not items or len(items) > MAX_MAP_ITEMS:
            raise ToolError(f"give 1 to {MAX_MAP_ITEMS} items")
        job_id = self._submit_job(caller, "map",
                                  {"template": template, "items": items, "schema": schema})
        return {"job_id": job_id, "state": "queued", "items": len(items)}

    def status(self, caller: Caller, job_id: str) -> dict:
        j = self._own_job(caller, job_id)
        out = {"job_id": j["id"], "kind": j["kind"], "state": j["state"],
               "progress": round(j["progress"] or 0, 3), "message": j["message"]}
        if j["state"] == "queued":
            queue = [q["id"] for q in self.store.queued_jobs(CLASS_RANK)]
            out["queued_ahead"] = queue.index(j["id"]) if j["id"] in queue else 0
        return out

    def result(self, caller: Caller, job_id: str) -> dict:
        j = self._own_job(caller, job_id)
        if j["state"] in ("queued", "running"):
            return {"job_id": j["id"], "state": j["state"], "progress": j["progress"]}
        return {"job_id": j["id"], "state": j["state"], "result": j["result"],
                "error": j["error"],
                "seconds": round((j["finished"] or 0) - (j["started"] or j["created"]), 2)}

    def cancel(self, caller: Caller, job_id: str) -> dict:
        self._own_job(caller, job_id)
        return {"job_id": job_id, "cancelled": self.scheduler.cancel(job_id)}

    async def repo(self, caller: Caller, url: str, ref: str | None = None) -> dict:
        try:
            meta = await self.repos.clone(url, ref, caller.name, use_token=caller.is_owner)
        except RepoError as e:
            raise ToolError(str(e)) from e
        files = self.repos.files(meta["handle"], caller.name)
        return {"handle": meta["handle"], "sha": meta["sha"], "file_count": len(files),
                "files": files[:500]}

    async def search(self, caller: Caller, query: str, corpus: str, k: int = 5) -> dict:
        k = max(1, min(k, 20))
        embed = lambda t: self.embed(caller, t)  # noqa: E731
        if corpus == "notes":
            self._require(caller, ["owner"], "the notes corpus")
            return {"state": "ready",
                    "results": await self.search_index.query(embed, "notes", query, k)}
        try:
            sha = self.repos.meta(corpus, caller.name)["sha"]
        except RepoError as e:
            raise ToolError(f"corpus must be 'notes' or one of your repo handles ({e})") from e
        # A repo is embedded once per commit, by a job: on the CPU that can take minutes.
        # One index job per handle at a time, so two never write the same corpus.
        mark_key = f"index:repo:{corpus}"
        mark = self.store.kv_get(mark_key)
        if mark and not mark.get("done"):
            job = self.store.get_job(mark["job"])
            if job and job["state"] in ("queued", "running"):
                return self._indexing(job["id"])
        elif mark and mark.get("sha") == sha:
            return {"state": "ready", "results": await self.search_index.query(
                embed, f"repo:{corpus}", query, k)}
        job_id = self._submit_job(caller, "index", {"handle": corpus})
        self.store.kv_set(mark_key, {"job": job_id, "sha": sha, "done": False})
        return self._indexing(job_id)

    @staticmethod
    def _indexing(job_id: str) -> dict:
        return {"state": "indexing", "job_id": job_id, "results": [],
                "message": "Indexing this repo first. Poll `status` with the job id, then "
                           "search again."}

    async def run(self, caller: Caller, code: str | None = None, command: str | None = None,
                  files: dict[str, str] | None = None, repo: str | None = None,
                  timeout: int | None = None) -> dict:
        self._require(caller, self.cfg.sandbox.allowed_classes, "run")
        try:
            repo_dir = self.repos.path(repo, caller.name) if repo else None
            res = await self.sandbox.run(code=code, command=command, files=files,
                                         repo=repo_dir, timeout=timeout)
        except (RepoError, ValueError) as e:
            raise ToolError(str(e)) from e
        return res.to_dict()

    def reviews(self, caller: Caller, repo: str | None = None, limit: int = 10) -> dict:
        self._require(caller, ["owner"], "reviews")
        return {"reviews": self.store.list_reviews(repo, max(1, min(limit, 50)))}

    def health(self, caller: Caller | None = None) -> dict:
        servers = {k: {"alias": s.alias, "model": s.model_file, "slots": s.slots,
                       "ctx_per_slot": s.ctx_per_slot}
                   for k, s in self.cfg.model_servers.items()}
        # Lanes that share one card (sgpu: main and bulk) show once, as "main+bulk".
        names: dict[int, list[str]] = {}
        for k, lane in self.lanes.items():
            names.setdefault(id(lane), []).append(k)
        lanes = {"+".join(ks): {**self.lanes[ks[0]].snapshot(), "model": self.models[ks[0]]}
                 for ks in names.values()}
        return {
            "uptime_s": round(time.time() - self.started),
            "gpu_mode": self.cfg.mode,
            "models": servers,
            "lanes": lanes,
            "queue": {"queued": self.store.count_jobs("queued"),
                      "running": self.store.count_jobs("running")},
            "power": self.power.state if self.power else None,
        }

    # job handlers

    def _job_caller(self, ctx: JobContext) -> Caller:
        return Caller(ctx.job["owner"], ctx.cls, self.store.job_key(ctx.id))

    async def _job_index(self, ctx: JobContext) -> dict:
        caller = self._job_caller(ctx)
        handle = ctx.job["payload"]["handle"]
        name = f"repo:{handle}"
        sha = self.repos.meta(handle, caller.name)["sha"]
        files = self.repos.read(handle, caller.name, ["*"], REPO_INDEX_CHARS)
        self.store.delete_corpus(name)  # drop any partial index from an interrupted run
        chunks = 0
        for i, (rel, text) in enumerate(files):
            chunks += await self.index(name, rel, text, rel, caller)
            ctx.progress((i + 1) / len(files), f"{i + 1}/{len(files)} files")
        self.store.kv_set(f"index:{name}", {"job": ctx.id, "sha": sha, "done": True})
        return {"handle": handle, "sha": sha, "files": len(files), "chunks": chunks,
                "truncated": sum(len(t) for _, t in files) >= REPO_INDEX_CHARS}

    async def _job_task(self, ctx: JobContext) -> dict:
        p = ctx.job["payload"]
        caller = self._job_caller(ctx)
        lane = "bulk" if p.get("fast") else "main"
        repo_ctx = self._repo_context(caller, p.get("repo"), p.get("paths"), lane)
        if p.get("execute"):
            return await self._execute(ctx, caller, p, repo_ctx)
        msgs = self._messages(p["task"], p.get("inputs", ""), repo_ctx)
        if p.get("schema"):
            data, comp = await self.structured(caller, lane, msgs, p["schema"], 4096)
            return {"output": data, "model": self.models[lane], "tokens": comp.completion_tokens}
        comp = await self.chat(caller, lane, msgs, 4096)
        return {"output": comp.text, "model": self.models[lane],
                "tokens": comp.completion_tokens}

    async def _execute(self, ctx: JobContext, caller: Caller, p: dict, repo_ctx: str) -> dict:
        repo_dir = self.repos.path(p["repo"], caller.name) if p.get("repo") else None
        msgs = self._messages(p["task"], p.get("inputs", ""), repo_ctx, EXECUTE_GUIDE)
        max_runs = self.cfg.jobs.execute_max_runs
        runs: list[dict] = []
        answer = ""
        for i in range(max_runs + 1):
            if i == max_runs:
                msgs.append({"role": "user", "content": "No runs left. Set done=true and give "
                                                        "the best answer from what you have."})
            step, _ = await self.structured(caller, "main", msgs, CODE_STEP_SCHEMA, 4096)
            if step["done"] or i == max_runs or not step["code"].strip():
                answer = step["answer"]
                break
            ctx.progress((i + 1) / (max_runs + 1), f"run {i + 1}")
            res = await self.sandbox.run(code=step["code"], repo=repo_dir)
            runs.append({"code": step["code"], "exit_code": res.exit_code,
                         "timed_out": res.timed_out, "stdout": res.stdout[-4000:],
                         "stderr": res.stderr[-2000:], "files": res.files})
            msgs += [
                {"role": "assistant", "content": json.dumps(step)},
                {"role": "user", "content": (
                    f"Exit code {res.exit_code}{' (timed out)' if res.timed_out else ''}.\n"
                    f"stdout:\n{res.stdout[-6000:]}\nstderr:\n{res.stderr[-3000:]}\n"
                    f"output files: {[f['name'] for f in res.files]}")},
            ]
        out: dict[str, Any] = {"answer": answer, "runs": runs, "model": self.models["main"]}
        if p.get("schema"):
            final = self._messages(f"Task: {p['task']}\n\nAnswer: {answer}\n\nGive this "
                                   "answer as JSON matching the schema.")
            out["output"], _ = await self.structured(caller, "main", final, p["schema"])
        return out

    async def _job_map(self, ctx: JobContext) -> dict:
        p = ctx.job["payload"]
        caller = self._job_caller(ctx)
        items = p["items"]
        done = 0

        async def one(i: int, item: Any) -> dict:
            nonlocal done
            text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
            msgs = self._messages(p["template"].replace("{item}", text))
            try:
                if p.get("schema"):
                    data, _ = await self.structured(caller, "bulk", msgs, p["schema"])
                    r = {"index": i, "output": data}
                else:
                    r = {"index": i, "output": (await self.chat(caller, "bulk", msgs)).text}
            except Exception as e:  # noqa: BLE001 - one bad item must not fail the map
                r = {"index": i, "error": f"{type(e).__name__}: {e}"}
            done += 1
            if done % max(1, len(items) // 20) == 0:
                ctx.progress(done / len(items), f"{done}/{len(items)} items")
            return r

        # The bulk lane caps concurrency; this only bounds how many tasks wait at once.
        sem = asyncio.Semaphore(self.cfg.lane_servers["bulk"].slots * 4)

        async def bounded(i: int, item: Any) -> dict:
            async with sem:
                return await one(i, item)

        results = await asyncio.gather(*(bounded(i, x) for i, x in enumerate(items)))
        return {"results": results, "errors": sum(1 for r in results if "error" in r),
                "model": self.models["bulk"]}

    # housekeeping

    async def housekeeping(self, every_s: float = 3600) -> None:
        while True:
            cutoff = time.time() - self.cfg.jobs.retention_hours * 3600
            with contextlib.suppress(Exception):
                self.store.purge_jobs(cutoff)
                self.repos.purge(cutoff)
                for name in self.store.corpora("repo:"):
                    handle = name.split(":", 1)[1]
                    if not (self.repos.root / handle).exists():
                        self.store.delete_corpus(name)
                for key in self.store.kv_keys("index:repo:"):
                    if not (self.repos.root / key.rsplit(":", 1)[1]).exists():
                        self.store.kv_delete(key)
            await asyncio.sleep(every_s)
