import json

import httpx
import httpx2
import pytest
from test_tools import make_lyra

from lyrad.auth import LiteLLMAuth, StaticAuth, bearer
from lyrad.server import build_app, render_status

pytestmark = pytest.mark.anyio


def test_bearer_parsing():
    assert bearer("Bearer abc") == "abc" and bearer("bearer  abc ") == "abc"
    assert bearer("Basic abc") is None and bearer(None) is None and bearer("Bearer ") is None


async def test_static_auth():
    a = StaticAuth("vignesh:owner:t1, krish:friends:t2")
    assert (await a.resolve("t1")).cls == "owner"
    assert (await a.resolve("t2")).name == "krish"
    assert await a.resolve("t3") is None
    with pytest.raises(ValueError):
        StaticAuth("x:admin:t")


async def test_litellm_auth_lookup_and_cache():
    calls = []
    keys = {
        "sk-v": {"key_alias": "vignesh", "metadata": {"lyra_class": "owner"}},
        "sk-k": {"user_id": "krish", "metadata": {}},
        "sk-blocked": {"key_alias": "old", "blocked": True},
    }

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.params["key"])
        assert req.headers["authorization"] == "Bearer master"
        info = keys.get(req.url.params["key"])
        return httpx.Response(200, json={"info": info}) if info else httpx.Response(404)

    a = LiteLLMAuth("http://lite", "master", transport=httpx.MockTransport(handler))
    v = await a.resolve("sk-v")
    assert (v.name, v.cls, v.key) == ("vignesh", "owner", "sk-v")
    assert (await a.resolve("sk-k")).cls == "friends"  # no class means friends
    assert await a.resolve("sk-blocked") is None
    assert await a.resolve("sk-unknown") is None
    await a.resolve("sk-v")
    assert calls.count("sk-v") == 1  # cached


async def test_litellm_auth_outage_is_not_cached():
    state = {"up": False, "calls": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        state["calls"] += 1
        if not state["up"]:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"info": {"key_alias": "vignesh",
                                                  "metadata": {"lyra_class": "owner"}}})

    a = LiteLLMAuth("http://lite", "master", transport=httpx.MockTransport(handler))
    assert await a.resolve("sk-v") is None  # LiteLLM still starting
    state["up"] = True
    assert (await a.resolve("sk-v")).cls == "owner"  # no lockout once it is back
    assert state["calls"] == 2


async def test_litellm_auth_5xx_not_cached_and_unknown_keys_expire_fast():
    codes = iter([503, 404, 200])

    def handler(req: httpx.Request) -> httpx.Response:
        code = next(codes)
        return httpx.Response(code, json={"info": {"key_alias": "new"}} if code == 200 else {})

    a = LiteLLMAuth("http://lite", "master", transport=httpx.MockTransport(handler),
                    negative_seconds=0)
    assert await a.resolve("sk-new") is None  # 503: not cached
    assert await a.resolve("sk-new") is None  # 404: cached for negative_seconds (0 here)
    assert (await a.resolve("sk-new")).name == "new"  # a key created just now works


async def test_litellm_auth_cache_is_bounded():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"info": {"key_alias": req.url.params["key"]}})

    a = LiteLLMAuth("http://lite", "master", transport=httpx.MockTransport(handler),
                    max_entries=3)
    for i in range(10):
        await a.resolve(f"sk-{i}")
    assert len(a._cache) == 3


@pytest.fixture
def app_env(tmp_path, example_cfg, sysfs, monkeypatch):
    lyra, provider = make_lyra(tmp_path, example_cfg, sysfs)
    lyra.power.tick()
    auth = StaticAuth("vignesh:owner:tok-v,krish:friends:tok-k")
    return build_app(lyra, auth, example_cfg, background=False), lyra, provider


async def test_http_auth_and_status(app_env):
    app, lyra, _ = app_env
    t = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=t, base_url="http://127.0.0.1:8090") as c:
        r = await c.post("/mcp", json={})
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
        r = await c.post("/mcp", json={}, headers={"Authorization": "Bearer wrong"})
        assert r.status_code == 401
        r = await c.get("/status")
        assert r.status_code == 200 and "Lyra" in r.text and "GPU 1" in r.text
        j = (await c.get("/status.json")).json()
        assert j["queue"] == {"queued": 0, "running": 0}


def test_status_page_escapes_and_flags_heat(app_env):
    _, lyra, _ = app_env
    h = lyra.health()
    h["power"]["gpus"][0]["junction_c"] = 97.0
    h["power"]["errors"] = ["<script>x</script>"]
    page = render_status(h)
    assert "<td class=hot>97.0 C</td>" in page and "&lt;script&gt;" in page


@pytest.mark.parametrize("mode", ["dgpu", "sgpu"])
async def test_mcp_roundtrip(tmp_path, example_cfg, sysfs, mode):
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    example_cfg.gpus.mode = mode
    lyra, provider = make_lyra(tmp_path, example_cfg, sysfs)
    app = build_app(lyra, StaticAuth("vignesh:owner:tok-v,krish:friends:tok-k"), example_cfg,
                    background=False)
    async with app.router.lifespan_context(app):
        http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app),
                                  base_url="http://127.0.0.1:8090",
                                  headers={"Authorization": "Bearer tok-k"})
        async with http, streamable_http_client("http://127.0.0.1:8090/mcp",
                                                http_client=http) as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as s:
                init = await s.initialize()
                assert ("one local model" in init.instructions) == (mode == "sgpu")
                names = {t.name for t in (await s.list_tools()).tools}
                assert names == {"ask", "submit", "map", "status", "result", "cancel", "repo",
                                 "search", "run", "reviews", "health"}
                r = await s.call_tool("ask", {"prompt": "hi", "fast": True})
                assert not r.is_error
                body = r.structured_content or json.loads(r.content[0].text)
                assert body["model"] == ("lyra-main" if mode == "sgpu" else "lyra-bulk")
                r = await s.call_tool("health", {})
                assert (r.structured_content or json.loads(r.content[0].text))["gpu_mode"] == mode
                assert provider.calls[-1]["key"] is None  # static tokens carry no key
                r = await s.call_tool("run", {"code": "print(1)"})
                assert r.is_error and "not available" in r.content[0].text


def test_status_page_sgpu(tmp_path, example_cfg):
    from test_tools import make_lyra

    example_cfg.gpus.mode = "sgpu"
    lyra, _ = make_lyra(tmp_path, example_cfg)
    page = render_status(lyra.health())
    assert "sgpu" in page and "main+bulk" in page and "lyra-bulk" not in page


def test_mcp_instructions_match_mode(example_cfg):
    from lyrad.server import instructions

    two = instructions(example_cfg)
    assert "two local models" in two and "GPU 1, 4 requests" in two
    example_cfg.gpus.mode = "sgpu"
    one = instructions(example_cfg)
    assert "one local model" in one and "GPU 1" not in one
