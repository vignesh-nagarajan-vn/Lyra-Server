"""HTTP app: MCP at /mcp behind bearer auth, plus the status page."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import html
import json
import logging
import os
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError as McpToolError
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Mount, Route

from .auth import Auth, Caller, LiteLLMAuth, StaticAuth, bearer
from .config import LyraConfig
from .providers import ProviderError
from .repos import RepoError
from .structured import StructuredOutputError
from .tools import Lyra, ToolError

# Failures the caller should see the reason for. Anything else is reported as a crash.
EXPECTED = (ToolError, ProviderError, StructuredOutputError, RepoError)


def expected_errors(fn):
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except EXPECTED as e:
            raise McpToolError(str(e)) from e

    return wrapper

log = logging.getLogger("lyrad.server")

OPEN_PATHS = ("/status", "/status.json", "/healthz")

INSTRUCTIONS = """Lyra is a home AI server. {models}
Use it to offload work, then check what comes back before acting on it. `ask` is synchronous
for short tasks; `submit` and `map` return a job id to poll with `status` and `result`. Pass a
`repo` handle instead of pasting files. Ask for a JSON `schema` when you will parse the output.
"""


def instructions(cfg: LyraConfig) -> str:
    """MCP instructions that match the GPU mode, so clients plan around the real capacity."""
    main = cfg.gpu0
    if cfg.single:
        models = (f"It runs one local model (GPU 0, {main.slots} request(s) at a time, "
                  f"{main.ctx_per_slot // 1024}K context). Bulk work (`map`, fast=true) shares "
                  "it, so keep `map` jobs small.")
    else:
        bulk = cfg.gpu1
        models = (f"It runs two local models: a main model (GPU 0, {main.slots} request(s) at a "
                  f"time, {main.ctx_per_slot // 1024}K context) and a bulk model (GPU 1, "
                  f"{bulk.slots} requests in parallel, {bulk.ctx_per_slot // 1024}K each).")
    return INSTRUCTIONS.format(models=models)


class BearerAuthMiddleware:
    """Rejects requests without a valid bearer token, except the open status paths."""

    def __init__(self, app, auth: Auth, open_paths: tuple[str, ...] = OPEN_PATHS):
        self.app = app
        self.auth = auth
        self.open_paths = open_paths

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] not in self.open_paths:
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            token = bearer(headers.get("authorization"))
            caller = await self.auth.resolve(token) if token else None
            if caller is None:
                resp = JSONResponse({"error": "missing or invalid bearer token"}, 401,
                                    headers={"WWW-Authenticate": "Bearer"})
                await resp(scope, receive, send)
                return
            scope.setdefault("state", {})["caller"] = caller
        await self.app(scope, receive, send)


async def _caller(ctx: Context, auth: Auth) -> Caller:
    req = getattr(ctx.request_context, "request", None)
    state = getattr(req, "scope", {}).get("state", {}) if req is not None else {}
    caller = state.get("caller") if isinstance(state, dict) else None
    if caller is None:
        token = bearer((ctx.headers or {}).get("authorization"))
        caller = await auth.resolve(token) if token else None
    if caller is None:
        raise ToolError("not authenticated")
    return caller


def build_mcp(lyra: Lyra, auth: Auth) -> MCPServer:
    mcp = MCPServer("lyra", instructions=instructions(lyra.cfg))

    @mcp.tool()
    @expected_errors
    async def ask(prompt: str, ctx: Context, context: str = "", repo: str | None = None,
                  paths: list[str] | None = None, schema: dict[str, Any] | None = None,
                  fast: bool = False) -> dict:
        """Quick synchronous answer from the main model (or the bulk model if fast=true).
        `context` is extra text; `repo` + `paths` (globs) add files from a repo handle.
        `schema` (JSON Schema) makes the answer validated JSON."""
        return await lyra.ask(await _caller(ctx, auth), prompt, context, repo, paths, schema,
                              fast)

    @mcp.tool()
    @expected_errors
    async def submit(task: str, ctx: Context, inputs: str = "", repo: str | None = None,
                     paths: list[str] | None = None, schema: dict[str, Any] | None = None,
                     execute: bool = False, fast: bool = False) -> dict:
        """Queue a longer task and get a job id. execute=true lets the model write Python,
        run it in the sandbox (datasets at /data, repo at /repo) and fix it, up to 3 runs."""
        return lyra.submit(await _caller(ctx, auth), task, inputs, repo, paths, schema,
                           execute, fast)

    @mcp.tool()
    @expected_errors
    async def map(template: str, items: list[Any], ctx: Context,
                  schema: dict[str, Any] | None = None) -> dict:
        """Run one prompt over many items on the bulk model (the main model with one GPU),
        as many at a time as it has slots. The template must
        contain {item}. Returns a job id; `result` gives one entry per item, in order."""
        return lyra.map(await _caller(ctx, auth), template, items, schema)

    @mcp.tool()
    @expected_errors
    async def status(job_id: str, ctx: Context) -> dict:
        """State and progress of a job."""
        return lyra.status(await _caller(ctx, auth), job_id)

    @mcp.tool()
    @expected_errors
    async def result(job_id: str, ctx: Context) -> dict:
        """Output of a finished job (or its state if it is still running)."""
        return lyra.result(await _caller(ctx, auth), job_id)

    @mcp.tool()
    @expected_errors
    async def cancel(job_id: str, ctx: Context) -> dict:
        """Cancel a queued or running job."""
        return lyra.cancel(await _caller(ctx, auth), job_id)

    @mcp.tool()
    @expected_errors
    async def repo(url: str, ctx: Context, ref: str | None = None) -> dict:
        """Clone https://github.com/<owner>/<repo> at a branch, tag or commit on Lyra and get
        a handle for ask, submit, search and run. Handles expire after a few days."""
        return await lyra.repo(await _caller(ctx, auth), url, ref)

    @mcp.tool()
    @expected_errors
    async def search(query: str, corpus: str, ctx: Context, k: int = 5) -> dict:
        """Semantic search. corpus is 'notes' (owner only) or a repo handle. The first search
        of a repo commit returns state='indexing' and a job id: poll `status`, then search
        again for state='ready' results."""
        return await lyra.search(await _caller(ctx, auth), query, corpus, k)

    @mcp.tool()
    @expected_errors
    async def run(ctx: Context, code: str | None = None, command: str | None = None,
                  files: dict[str, str] | None = None, repo: str | None = None,
                  timeout: int | None = None) -> dict:
        """Run Python `code` (or a shell `command`) in a no-network sandbox with numpy,
        pandas, scikit-learn and CPU PyTorch. `files` are written to /work first; write
        outputs to /work/out. Owner only."""
        return await lyra.run(await _caller(ctx, auth), code, command, files, repo, timeout)

    @mcp.tool()
    @expected_errors
    async def reviews(ctx: Context, repo: str | None = None, limit: int = 10) -> dict:
        """Latest repo watcher reviews of commits and PRs (owner only)."""
        return lyra.reviews(await _caller(ctx, auth), repo, limit)

    @mcp.tool()
    @expected_errors
    async def health(ctx: Context) -> dict:
        """Temperatures, power, fan duty, queue depth and loaded models."""
        return lyra.health(await _caller(ctx, auth))

    return mcp


STATUS_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="10"><title>Lyra status</title>
<style>
:root{{--bg:#fafaf9;--fg:#1c1917;--muted:#78716c;--card:#fff;--line:#e7e5e4;--hot:#b91c1c}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0c0a09;--fg:#e7e5e4;--muted:#a8a29e;
--card:#1c1917;--line:#292524;--hot:#f87171}}}}
body{{margin:0;padding:24px 16px;background:var(--bg);color:var(--fg);
font:15px/1.5 system-ui,sans-serif}}main{{max-width:760px;margin:auto}}
h1{{font-size:20px;margin:0 0 4px}}p.sub{{color:var(--muted);margin:0 0 20px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;
margin-bottom:12px}}h2{{font-size:13px;text-transform:uppercase;letter-spacing:.05em;
color:var(--muted);margin:0 0 8px}}table{{width:100%;border-collapse:collapse}}
td,th{{text-align:left;padding:4px 6px;border-top:1px solid var(--line);font-variant-numeric:
tabular-nums}}th{{color:var(--muted);font-weight:500;border-top:0}}.hot{{color:var(--hot)}}
</style></head><body><main><h1>Lyra</h1><p class="sub">{sub}</p>{body}</main></body></html>"""


def _fmt(v: Any, unit: str = "") -> str:
    return "–" if v is None else f"{v}{unit}"


def render_status(h: dict) -> str:
    p = h.get("power") or {}
    sub = (f"{h.get('gpu_mode', 'dgpu')} · up {h['uptime_s'] // 3600}h "
           f"{h['uptime_s'] % 3600 // 60}m · "
           f"{'quiet hours' if p.get('quiet') else 'normal hours'} · "
           f"fans {p.get('fans', 'unknown')} {_fmt(p.get('fan_duty'), '%')}")
    rows = "".join(
        f"<tr><td>GPU {g['gpu']}</td><td>{_fmt(g['edge_c'], ' C')}</td>"
        f"<td{' class=hot' if (g['junction_c'] or 0) >= 95 else ''}>"
        f"{_fmt(g['junction_c'], ' C')}</td>"
        f"<td{' class=hot' if (g['mem_c'] or 0) >= 85 else ''}>{_fmt(g['mem_c'], ' C')}</td>"
        f"<td>{_fmt(g['power_w'], ' W')} / {_fmt(g['cap_w'], ' W')}</td>"
        f"<td>{_fmt(g['vram_used_gib'], ' GiB')}</td></tr>" for g in p.get("gpus", []))
    gpus = ("<section><h2>GPUs</h2><table><tr><th></th><th>Edge</th><th>Junction</th>"
            f"<th>Memory</th><th>Power / cap</th><th>VRAM</th></tr>{rows}</table></section>"
            if rows else "<section><h2>GPUs</h2>No sensor data.</section>")
    lanes = "".join(
        f"<tr><td>{html.escape(k)}</td><td>{html.escape(v['model'])}</td>"
        f"<td>{v['in_use']}/{v['capacity']}</td><td>{v['waiting']}</td></tr>"
        for k, v in h["lanes"].items())
    models = ("<section><h2>Models</h2><table><tr><th>Lane</th><th>Model</th><th>Busy</th>"
              f"<th>Waiting</th></tr>{lanes}</table></section>")
    q = h["queue"]
    queue = (f"<section><h2>Jobs</h2>{q['running']} running, {q['queued']} queued</section>")
    errs = "".join(f"<li>{html.escape(e)}</li>" for e in p.get("errors", []))
    errors = f"<section><h2>Warnings</h2><ul>{errs}</ul></section>" if errs else ""
    return STATUS_HTML.format(sub=html.escape(sub), body=gpus + models + queue + errors)


def build_app(lyra: Lyra, auth: Auth, cfg: LyraConfig, background: bool = True) -> Starlette:
    mcp = build_mcp(lyra, auth)
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=cfg.server.allowed_hosts,
        allowed_origins=[f"http://{h}" for h in cfg.server.allowed_hosts])
    mcp_app = mcp.streamable_http_app(streamable_http_path="/mcp", transport_security=security,
                                      host=cfg.server.host)

    async def status_page(_: Request) -> HTMLResponse:
        return HTMLResponse(render_status(lyra.health()))

    async def status_json(_: Request) -> JSONResponse:
        return JSONResponse(lyra.health())

    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True})

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        tasks: list[asyncio.Task] = []
        async with mcp.session_manager.run():
            if background:
                tasks.append(asyncio.create_task(lyra.scheduler.run()))
                tasks.append(asyncio.create_task(lyra.housekeeping()))
                if lyra.power:
                    tasks.append(asyncio.create_task(lyra.power.run()))
                tasks += [asyncio.create_task(w.run()) for w in lyra.workflows]
            try:
                yield
            finally:
                await lyra.scheduler.stop()
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    app = Starlette(routes=[Route("/status", status_page), Route("/status.json", status_json),
                            Route("/healthz", healthz), Mount("/", app=mcp_app)],
                    lifespan=lifespan)
    app.add_middleware(BearerAuthMiddleware, auth=auth)
    return app


def make_auth(cfg: LyraConfig) -> Auth:
    if cfg.auth.mode == "static":
        return StaticAuth(os.environ.get("LYRA_STATIC_TOKENS", ""))
    master = os.environ.get("LITELLM_MASTER_KEY")
    if not master:
        raise ValueError("LITELLM_MASTER_KEY is not set")
    return LiteLLMAuth(cfg.litellm.url, master, cfg.auth.cache_seconds)


def build_lyra(cfg: LyraConfig, sysfs: str = "/sys") -> Lyra:
    """Wire up the real services from lyra.toml and the environment."""
    from pathlib import Path

    from .hw import PowerController
    from .providers import LiteLLMProvider
    from .repos import RepoManager
    from .sandbox import DockerRunner, Sandbox
    from .store import Store
    from .workflows import NotesDigest, RepoWatcher

    bg_key = os.environ.get("LYRA_BACKGROUND_KEY")
    token = os.environ.get("GITHUB_TOKEN") or None
    data = Path(cfg.paths.data_dir)
    lyra = Lyra(
        cfg,
        LiteLLMProvider(cfg.litellm.url, bg_key),
        Store(data / "lyra.db"),
        Sandbox(cfg.sandbox, cfg.paths.scratch_dir,
                DockerRunner(cfg.sandbox, cfg.paths.datasets_dir)),
        RepoManager(Path(cfg.paths.scratch_dir) / "repos", token),
        PowerController(cfg.power, cfg.fans, sysfs),
        bg_key,
    )
    wf = []
    if cfg.workflows.repo_watcher.enabled:
        wf.append(RepoWatcher(lyra, cfg.workflows.repo_watcher, token))
    if cfg.workflows.notes_digest.enabled:
        wf.append(NotesDigest(lyra, cfg.workflows.notes_digest))
    lyra.workflows = wf
    log.info("lyrad ready (%s): %s", cfg.mode,
             json.dumps({k: s.alias for k, s in cfg.lane_servers.items()}))
    return lyra
