import json
import os
import re
from pathlib import Path

import httpx
import pytest

from lyrad.cli import main
from lyrad.keys import create_key, load_env_file, revoke_key

ROOT = Path(__file__).resolve().parents[3]  # repo root
SW = ROOT / "software"


def test_plugin_files():
    plugin = json.loads((SW / "lyrac/.claude-plugin/plugin.json").read_text())
    assert plugin["name"] == "lyrac"
    market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
    assert market["name"] == "lyra"
    entry = market["plugins"][0]
    assert entry["name"] == "lyrac" and entry["source"] == "./software/lyrac"
    assert (ROOT / entry["source"] / ".claude-plugin/plugin.json").exists()
    mcp = json.loads((SW / "lyrac/.mcp.json").read_text())["mcpServers"]["lyra"]
    assert mcp["type"] == "http" and mcp["url"].endswith(":8090/mcp}")
    assert mcp["headers"]["Authorization"] == "Bearer ${LYRA_API_KEY}"


def test_skill_names_real_tools():
    import asyncio

    from lyrad.auth import StaticAuth
    from lyrad.server import build_mcp

    text = (SW / "lyrac/skills/lyra-delegate/SKILL.md").read_text(encoding="utf-8")
    front = re.match(r"^---\nname: (\S+)\ndescription: (.+?)\n---\n", text, re.S)
    assert front and front.group(1) == "lyra-delegate" and len(front.group(2)) < 1024
    # build_mcp only reads the Lyra object's config; no tool is called here.
    from types import SimpleNamespace

    from lyrad.config import LyraConfig

    stub = SimpleNamespace(cfg=LyraConfig())
    tools = {t.name for t in asyncio.run(build_mcp(stub, StaticAuth("")).list_tools())}
    section = text.split("## Tools", 1)[1].split("\n## ", 1)[0]
    mentioned = {n for cell in re.findall(r"^\| (`[^|]+?) \|", section, re.M)
                 for n in re.findall(r"`(\w+)`", cell)}
    assert len(mentioned) == 11 and mentioned == tools, mentioned ^ tools


def test_setup_script_is_lf_and_has_steps():
    raw = (SW / "deploy/setup-lyra.sh").read_bytes()
    assert b"\r\n" not in raw and raw.startswith(b"#!/usr/bin/env bash")
    steps = re.search(rb"STEPS_ALL=\(([^)]*)\)", raw).group(1).split()
    for s in steps:
        assert b"step_" + s + b"()" in raw


def test_create_and_revoke_key():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.path, json.loads(req.content), req.headers["authorization"]))
        if req.url.path == "/key/generate":
            return httpx.Response(200, json={"key": "sk-new"})
        return httpx.Response(200, json={"deleted_keys": ["sk-new"]})

    t = httpx.MockTransport(handler)
    r = create_key("http://lite/", "master", "krish", "friends", rpm=30, transport=t)
    assert r["key"] == "sk-new"
    path, body, auth = seen[0]
    assert path == "/key/generate" and auth == "Bearer master"
    assert body == {"key_alias": "krish", "metadata": {"lyra_class": "friends"}, "rpm_limit": 30}
    revoke_key("http://lite", "master", "sk-new", transport=t)
    assert seen[1][:2] == ("/key/delete", {"keys": ["sk-new"]})
    with pytest.raises(ValueError):
        create_key("http://lite", "m", "x", "admin", transport=t)


def test_env_file(tmp_path, monkeypatch):
    p = tmp_path / "lyra.env"
    p.write_text("# c\nLYRA_T1=a=b\nLYRA_T2=\nLYRA_T3=keep\n")
    monkeypatch.setenv("LYRA_T3", "already")
    monkeypatch.delenv("LYRA_T1", raising=False)
    load_env_file(p)
    assert os.environ["LYRA_T1"] == "a=b" and "LYRA_T2" not in os.environ
    assert os.environ["LYRA_T3"] == "already"
    load_env_file(tmp_path / "missing.env")


def test_cli_key_needs_master(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "lyra.toml"
    cfg.write_text(f'[paths]\nenv_file = "{(tmp_path / "none.env").as_posix()}"\n')
    monkeypatch.delenv("LITELLM_MASTER_KEY", raising=False)
    assert main(["--config", str(cfg), "key", "create", "v", "--class", "owner"]) == 1
    assert "LITELLM_MASTER_KEY" in capsys.readouterr().err
