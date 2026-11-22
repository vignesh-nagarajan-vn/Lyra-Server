"""`lyrad bench`: llama-bench speeds plus a long-prompt test against the running server."""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath

import httpx

from .config import LyraConfig
from .hw import find_gpus

NEEDLE = "The vault code is 4417."


def llama_bench_args(cfg: LyraConfig, which: str, model_file: str | None = None) -> list[str]:
    s = cfg.model_servers[which]
    model = PurePosixPath(cfg.paths.models_dir) / (model_file or s.model_file)
    return [
        str(PurePosixPath(cfg.paths.llama_cpp_bin) / "llama-bench"),
        "-m", str(model), "-p", "512", "-n", "128", "-r", "3",
        "-ngl", str(s.gpu_layers), "-fa", "1" if s.flash_attn else "0",
        "-dev", s.device, "-o", "json",
    ]


def parse_llama_bench(text: str) -> dict[str, float]:
    """Average tok/s for the pp512 and tg128 rows of llama-bench's JSON output."""
    out = {}
    for row in json.loads(text):
        if row.get("n_prompt") and not row.get("n_gen"):
            out[f"pp{row['n_prompt']}"] = round(float(row["avg_ts"]), 1)
        elif row.get("n_gen") and not row.get("n_prompt"):
            out[f"tg{row['n_gen']}"] = round(float(row["avg_ts"]), 1)
    return out


def long_prompt(tokens: int, salt: int = 0) -> str:
    """About `tokens` tokens of numbered filler with one fact in the middle."""
    n = max(10, tokens // 16)
    lines = [f"Line {i}: the inventory count for shelf {(i + salt) % 97} was checked and logged."
             for i in range(n)]
    lines.insert(n // 2, NEEDLE)
    return "\n".join(lines) + "\n\nWhat is the vault code? Reply with the number only."


def _post(base_url: str, body: dict, timeout: float,
          transport: httpx.BaseTransport | None) -> tuple[dict, float]:
    t0 = time.monotonic()
    with httpx.Client(timeout=timeout, transport=transport) as c:
        r = c.post(f"{base_url}/v1/chat/completions", json=body)
        r.raise_for_status()
        return r.json(), time.monotonic() - t0


def server_speed(base_url: str, alias: str, reps: int = 3, timeout: float = 600,
                 transport: httpx.BaseTransport | None = None) -> dict[str, float]:
    """pp512 and tg128 measured through llama-server's own timings, so the server can stay up."""
    pp, tg = [], []
    for i in range(reps):
        body = {"model": alias, "max_tokens": 128, "temperature": 0, "ignore_eos": True,
                "cache_prompt": False,
                "messages": [{"role": "user", "content": long_prompt(512, salt=i)}]}
        data, _ = _post(base_url, body, timeout, transport)
        t = data.get("timings") or {}
        if "prompt_per_second" in t:
            pp.append(t["prompt_per_second"])
        if "predicted_per_second" in t:
            tg.append(t["predicted_per_second"])
    out = {}
    if pp:
        out["pp512"] = round(sum(pp) / len(pp), 1)
    if tg:
        out["tg128"] = round(sum(tg) / len(tg), 1)
    return out


def run_long_prompt(base_url: str, alias: str, tokens: int, timeout: float = 1800,
                    transport: httpx.BaseTransport | None = None) -> dict:
    body = {"model": alias, "max_tokens": 16, "temperature": 0, "cache_prompt": False,
            "messages": [{"role": "user", "content": long_prompt(tokens)}]}
    data, wall = _post(base_url, body, timeout, transport)
    timings = data.get("timings") or {}
    answer = data["choices"][0]["message"]["content"] or ""
    prompt_n = timings.get("prompt_n") or (data.get("usage") or {}).get("prompt_tokens")
    prompt_s = timings["prompt_ms"] / 1000 if "prompt_ms" in timings else wall
    return {
        "prompt_tokens": prompt_n,
        "prompt_seconds": round(prompt_s, 2),
        "prompt_tok_s": round(prompt_n / prompt_s, 1) if prompt_n and prompt_s else None,
        "found_needle": "4417" in answer,
    }


def run_bench(cfg: LyraConfig, which: str, label: str, out_dir: str | Path, *,
              model_file: str | None = None, use_llama_bench: bool = False,
              long_tokens: int | None = None, sysfs: str = "/sys",
              runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
              transport: httpx.BaseTransport | None = None) -> dict:
    """Bench one model server. By default everything goes through the running llama-server.
    With use_llama_bench, llama-bench loads its own copy, so that card's server must be stopped
    and the long-prompt test is skipped."""
    if which not in cfg.model_servers:
        raise ValueError(f"{which} does not run in {cfg.mode} mode")
    s = cfg.model_servers[which]
    base = f"http://127.0.0.1:{s.port}"
    result: dict = {"label": label, "server": which, "model": model_file or s.model_file,
                    "ctx": s.ctx, "slots": s.slots, "cap_w": cfg.power.cap_watts,
                    "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    if use_llama_bench:
        proc = runner(llama_bench_args(cfg, which, model_file), capture_output=True, text=True,
                      check=True)
        result.update(parse_llama_bench(proc.stdout))
        result["method"] = "llama-bench"
    else:
        result.update(server_speed(base, s.alias, transport=transport))
        tokens = long_tokens or s.ctx_per_slot - 512
        result["long_prompt"] = run_long_prompt(base, s.alias, tokens, transport=transport)
        result["method"] = "server"
    gpus = find_gpus(sysfs, cfg.power.cards)
    idx = {"gpu0": 0, "gpu1": 1}.get(which)
    if idx is not None and idx < len(gpus):
        result["hw"] = gpus[idx].snapshot()

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{time.strftime('%Y%m%d-%H%M%S')}-{label}.json"
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    result["path"] = str(path)
    return result


def markdown_row(r: dict) -> str:
    """A row for the GPU 0 results table in docs/benchmarks.md."""
    lp = r.get("long_prompt", {})
    hw = r.get("hw", {})

    def f(v):
        return "" if v is None else str(v)

    return (f"| {r['model']} | {r['ctx']} | on | {f(r.get('pp512'))} | {f(r.get('tg128'))} | "
            f"{f(lp.get('prompt_seconds'))} | {f(hw.get('vram_used_gib'))} | | |")
