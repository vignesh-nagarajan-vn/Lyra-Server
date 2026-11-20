"""lyrad command line."""

from __future__ import annotations

import argparse
import sys

from .config import load_config

DEFAULT_CONFIG = "/etc/lyra/lyra.toml"


def cmd_check(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    for name, s in cfg.model_servers.items():
        print(f"{name}: {s.alias} on :{s.port}, {s.model_file}, "
              f"{s.slots} slot(s) x {s.ctx_per_slot} tokens")
    print(f"power: {cfg.power.cap_watts} W, quiet {cfg.power.quiet_hours} at "
          f"{cfg.power.quiet_cap_watts} W; fans {'on' if cfg.fans.enabled else 'BIOS'}")
    print("config OK")
    return 0


def cmd_gen(args: argparse.Namespace) -> int:
    from .generate import write_all

    for p in write_all(load_config(args.config), args.out):
        print(p)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lyrad", description="Lyra daemon and tools")
    p.add_argument("--config", default=DEFAULT_CONFIG, help="path to lyra.toml")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="validate lyra.toml").set_defaults(func=cmd_check)

    g = sub.add_parser("gen", help="write service configs from lyra.toml")
    g.add_argument("--out", default="/etc/lyra/generated")
    g.set_defaults(func=cmd_gen)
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
