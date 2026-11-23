import datetime as dt
import json
import subprocess

import httpx
import pytest

from lyrad.bench import (
    NEEDLE,
    llama_bench_args,
    long_prompt,
    markdown_row,
    parse_llama_bench,
    run_bench,
)
from lyrad.hw import find_gpus

LLAMA_BENCH_JSON = json.dumps([
    {"n_prompt": 512, "n_gen": 0, "avg_ts": 431.27},
    {"n_prompt": 0, "n_gen": 128, "avg_ts": 52.04},
])


def test_find_gpus_and_snapshot(sysfs):
    gpus = find_gpus(sysfs)
    assert [g.pci for g in gpus] == ["0000:03:00.0", "0000:06:00.0"]
    snap = gpus[1].snapshot()
    assert snap["junction_c"] == 61.0 and snap["power_w"] == 120.0 and snap["cap_w"] == 220.0
    assert snap["vram_used_gib"] == 14.0
    assert gpus[0].cap_range() == (90.0, 300.0)
    assert [g.pci for g in find_gpus(sysfs, ["0000:06:00.0", "0000:03:00.0"])] == \
        ["0000:06:00.0", "0000:03:00.0"]
    assert find_gpus(sysfs / "missing") == []


def test_llama_bench_parse_and_args(example_cfg):
    assert parse_llama_bench(LLAMA_BENCH_JSON) == {"pp512": 431.3, "tg128": 52.0}
    a = llama_bench_args(example_cfg, "gpu0")
    assert a[a.index("-dev") + 1] == "Vulkan0" and a[-1] == "json"


def test_long_prompt_has_needle():
    p = long_prompt(2000)
    assert NEEDLE in p and 1500 < len(p) // 4 < 3500


def _server(req: httpx.Request) -> httpx.Response:
    body = json.loads(req.content)
    content = body["messages"][0]["content"]
    long = NEEDLE in content and body["max_tokens"] == 16
    return httpx.Response(200, json={
        "choices": [{"message": {"content": "4417" if long else "x"}}],
        "timings": {"prompt_n": 30000 if long else 512, "prompt_ms": 120000 if long else 1200,
                    "prompt_per_second": 420.0, "predicted_per_second": 50.0}})


def test_run_bench_through_server(example_cfg, sysfs, tmp_path):
    r = run_bench(example_cfg, "gpu0", "gemma", tmp_path, sysfs=str(sysfs),
                  transport=httpx.MockTransport(_server))
    assert r["pp512"] == 420.0 and r["tg128"] == 50.0 and r["method"] == "server"
    assert r["long_prompt"] == {"prompt_tokens": 30000, "prompt_seconds": 120.0,
                                "prompt_tok_s": 250.0, "found_needle": True}
    assert r["hw"]["pci"] == "0000:03:00.0"
    with open(r["path"], encoding="utf-8") as f:
        assert json.load(f)["label"] == "gemma"
    assert markdown_row(r).startswith("| gemma-4-26B-A4B-it-qat-q4_0.gguf | 32768 | on | 420.0")


def test_run_bench_llama_bench(example_cfg, tmp_path):
    def fake_run(args, **kw):
        assert args[0].endswith("llama-bench")
        return subprocess.CompletedProcess(args, 0, stdout=LLAMA_BENCH_JSON)

    r = run_bench(example_cfg, "gpu1", "e4b", tmp_path, use_llama_bench=True,
                  runner=fake_run, sysfs=str(tmp_path / "none"))
    assert r["pp512"] == 431.3 and "long_prompt" not in r


def test_bench_gpu1_refused_in_sgpu(example_cfg, sysfs, tmp_path):
    example_cfg.gpus.mode = "sgpu"
    with pytest.raises(ValueError, match="sgpu"):
        run_bench(example_cfg, "gpu1", "bulk", tmp_path, sysfs=str(sysfs))


def test_power_finds_cards_that_appear_late(example_cfg, tmp_path):
    from conftest import make_sysfs

    from lyrad.hw import PowerController

    root = make_sysfs(tmp_path / "sys", gpus=())
    noon = lambda: dt.datetime(2026, 11, 20, 12)  # noqa: E731 - outside quiet hours
    pc = PowerController(example_cfg.power, example_cfg.fans, root, noon)
    assert pc.gpus == [] and "no amdgpu cards found" in pc.errors
    make_sysfs(tmp_path / "late", gpus=("0000:03:00.0",), fan_chip=None)
    late = tmp_path / "late" / "class" / "hwmon" / "hwmon2"
    late.rename(root / "class" / "hwmon" / "hwmon2")
    state = pc.tick()
    assert len(pc.gpus) == 1 and state["caps_w"] == [140]
    assert "no amdgpu cards found" not in pc.errors
