"""lyrad command line."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from .config import load_config, total_ram_mib

DEFAULT_CONFIG = "/etc/lyra/lyra.toml"


def _cfg(args: argparse.Namespace):
    """lyra.toml with the GPU mode resolved: --gpus, else [gpus] mode, else the cards in sysfs."""
    return load_config(args.config, sysfs=args.sysfs, mode=args.gpus)


def cmd_check(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    print(f"gpu mode: {cfg.mode}" + (" (bulk lane shares GPU 0)" if cfg.single else ""))
    for name, s in cfg.model_servers.items():
        print(f"{name}: {s.alias} on :{s.port}, {s.model_file}, "
              f"{s.slots} slot(s) x {s.ctx_per_slot} tokens")
    print(f"power: {cfg.power.cap_watts} W, quiet {cfg.power.quiet_hours} at "
          f"{cfg.power.quiet_cap_watts} W; fans {'on' if cfg.fans.enabled else 'BIOS'}")
    ram = total_ram_mib()
    print(f"sandbox: {cfg.sandbox.memory_limit()} memory"
          + (f" of {ram / 1024:.1f} GiB RAM" if ram else "")
          + (" (auto)" if cfg.sandbox.memory == "auto" else ""))
    print("config OK")
    return 0


def cmd_gen(args: argparse.Namespace) -> int:
    from .generate import write_all

    for p in write_all(_cfg(args), args.out):
        print(p)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import logging

    import uvicorn

    from .server import build_app, build_lyra, make_auth

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    cfg = _cfg(args)
    app = build_app(build_lyra(cfg, args.sysfs), make_auth(cfg), cfg)
    uvicorn.run(app, host=cfg.server.host, port=cfg.server.port, log_level="info")
    return 0


def _data_dir(args: argparse.Namespace, sub: str) -> Path:
    if getattr(args, "out", None):
        return Path(args.out)
    return Path(load_config(args.config).paths.data_dir) / sub


def cmd_bench(args: argparse.Namespace) -> int:
    from .bench import markdown_row, run_bench

    cfg = _cfg(args)
    r = run_bench(cfg, args.server, args.label, _data_dir(args, "bench"),
                  model_file=args.model_file, use_llama_bench=args.llama_bench,
                  long_tokens=args.long_tokens, sysfs=args.sysfs)
    print(json.dumps(r, indent=2))
    print("\nbenchmarks.md row:\n" + markdown_row(r))
    return 0


def _eval_provider(args: argparse.Namespace):
    from .providers import LiteLLMProvider, MockProvider

    if args.mock:
        return MockProvider()
    base = args.base_url or load_config(args.config).litellm.url
    key = os.environ.get("LYRA_EVAL_KEY") or os.environ.get("LITELLM_MASTER_KEY")
    return LiteLLMProvider(base, key)


def cmd_eval_run(args: argparse.Namespace) -> int:
    from .evals.runner import run_eval, select_tasks

    tasks = select_tasks(args.section, args.task)
    if not tasks:
        print("lyrad: no tasks match", file=sys.stderr)
        return 1
    asyncio.run(run_eval(_eval_provider(args), args.model, args.label,
                         _data_dir(args, "evals/runs"), tasks=tasks))
    return 0


def cmd_eval_pack(args: argparse.Namespace) -> int:
    from .evals.runner import make_pack

    pack = make_pack(args.run_a, args.run_b, args.out)
    print(f"pack: {pack}\nOpen a Claude Code session in that folder and ask it to follow "
          "JUDGE.md, then run: lyrad eval report <pack>")
    return 0


def cmd_eval_report(args: argparse.Namespace) -> int:
    from .evals.runner import report

    print(report(args.pack, args.scores))
    return 0


def cmd_key(args: argparse.Namespace) -> int:
    from .keys import create_key, load_env_file, revoke_key

    cfg = load_config(args.config)
    load_env_file(cfg.paths.env_file)
    master = os.environ.get("LITELLM_MASTER_KEY")
    if not master:
        print("lyrad: LITELLM_MASTER_KEY is not set (run with sudo to read lyra.env)",
              file=sys.stderr)
        return 1
    if args.key_cmd == "create":
        r = create_key(cfg.litellm.url, master, args.name, args.cls, rpm=args.rpm,
                       max_budget=args.budget)
        print(f"{args.name} ({args.cls}): {r['key']}")
        print("Shown once. Give it to them privately.")
    else:
        revoke_key(cfg.litellm.url, master, args.key)
        print("revoked")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lyrad", description="Lyra daemon and tools")
    p.add_argument("--config", default=DEFAULT_CONFIG, help="path to lyra.toml")
    p.add_argument("--gpus", choices=["auto", "dgpu", "sgpu"],
                   help="GPU mode, overrides [gpus] mode (dgpu: two cards, sgpu: one)")
    p.add_argument("--sysfs", default="/sys", help="where to count amdgpu cards for auto mode")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="validate lyra.toml").set_defaults(func=cmd_check)
    sub.add_parser("serve", help="run the daemon").set_defaults(func=cmd_serve)

    g = sub.add_parser("gen", help="write service configs from lyra.toml")
    g.add_argument("--out", default="/etc/lyra/generated")
    g.set_defaults(func=cmd_gen)

    b = sub.add_parser("bench", help="measure one model server")
    b.add_argument("server", choices=["gpu0", "gpu1", "embeddings"], help="gpu1: dgpu only")
    b.add_argument("--label", required=True)
    b.add_argument("--model-file", help="record a different model file than lyra.toml's")
    b.add_argument("--llama-bench", action="store_true",
                   help="use llama-bench instead (stop this card's llama-server first)")
    b.add_argument("--long-tokens", type=int, help="long-prompt size (default: one full slot)")
    b.add_argument("--out", help="results folder (default: <data_dir>/bench)")
    b.set_defaults(func=cmd_bench)

    e = sub.add_parser("eval", help="run, pack and report the eval task set")
    esub = e.add_subparsers(dest="eval_cmd", required=True)
    er = esub.add_parser("run", help="run the task set on one model")
    er.add_argument("--model", required=True,
                    help="model name, e.g. lyra-main (lyra-bulk is GPU 0 in sgpu)")
    er.add_argument("--label", required=True, help="name for this run, e.g. gemma-26b")
    er.add_argument("--base-url", help="OpenAI-compatible base URL (default: LiteLLM)")
    er.add_argument("--section", action="append", help="only these sections (repeatable)")
    er.add_argument("--task", action="append", help="only these task ids (repeatable)")
    er.add_argument("--mock", action="store_true", help="use the mock provider")
    er.add_argument("--out", help="runs folder (default: <data_dir>/evals/runs)")
    er.set_defaults(func=cmd_eval_run)
    ep = esub.add_parser("pack", help="blind A/B pack from two runs for Claude Code to score")
    ep.add_argument("run_a")
    ep.add_argument("run_b")
    ep.add_argument("--out", help="packs folder (default: next to the runs folder)")
    ep.set_defaults(func=cmd_eval_pack)
    eo = esub.add_parser("report", help="unblind a scored pack")
    eo.add_argument("pack")
    eo.add_argument("--scores", help="scores file (default: <pack>/scores.json)")
    eo.set_defaults(func=cmd_eval_report)

    k = sub.add_parser("key", help="make or revoke a LiteLLM key for one person")
    ksub = k.add_subparsers(dest="key_cmd", required=True)
    kc = ksub.add_parser("create")
    kc.add_argument("name")
    kc.add_argument("--class", dest="cls", required=True,
                    choices=["owner", "friends", "background"])
    kc.add_argument("--rpm", type=int, help="requests per minute limit")
    kc.add_argument("--budget", type=float, help="LiteLLM max_budget")
    kc.set_defaults(func=cmd_key)
    kr = ksub.add_parser("revoke")
    kr.add_argument("key")
    kr.set_defaults(func=cmd_key)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError) as e:
        print(f"lyrad: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
