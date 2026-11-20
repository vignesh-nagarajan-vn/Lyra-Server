# CLAUDE.md

Agent context for Lyra-Server. Read first every session.

## Rules

- Commit messages: short to moderate length. No Claude co-author trailer or any other sign of Claude involvement.
- Notes and addenda to this file stay concise.

## Goal

A home AI server that any of Vignesh's devices (and friends) can reach to offload and delegate AI work, including from Claude Code, and that runs SLM workflows 24/7. Nothing heavy runs on client devices. Requirements:

- Under $500 total.
- Small and compact.
- Aesthetic (personal preference).
- Quiet: a hum under max load is the ceiling.
- Most important: runs real models in a split workflow: a main worker and a bulk worker on separate GPUs. Claude (or the gateway) does the routing, so no GPU is spent on a router model.
- Model choice: the most capable models that fit without a real quality loss (native 4-bit or QAT, no aggressive quants).

## Current spec: v2 (2026-11-19)

Full spec: [docs/lyra-spec-v2.pdf](docs/lyra-spec-v2.pdf). Prices are live eBay, checked 2026-11-17 (PSU and case 2026-11-19; case from Newegg). v2 swaps the PSU and case, uses Krish's board, CPU and RAM, and the 140 W cap. Old versions go in `docs/archive-specs/`.

| Part | Choice | Price |
|---|---|---|
| GPUs | 2x AMD Radeon Instinct MI25 16 GB HBM2 (used, passive) | $149.98 |
| Board/CPU/RAM | From Krish: his old, functional board, CPU and 16 GB DDR4 (models TBD) | $0.00 |
| PSU | Corsair TX750M 750 W Gold, used, all cables, 4x 6+2-pin (offer $38, max $40). Backup: EVGA SuperNOVA 750 G2, Houston, $47.60 shipped, no returns, confirm cables | $44.99 |
| Case | Cooler Master Q300L V3 (Newegg, $39.98 + $0.99 shipping), 34.5 L (386 x 230 x 389 mm), 366 mm GPU, bottom PSU up to 200 mm, 140 mm rear fan included | $40.97 |
| SSD | SanDisk Z400s 256 GB, used | $24.95 |
| Fans | ARCTIC P12 Pro PST 5-pack: 2 in series on duct, 2 top exhaust, 1 spare | $24.59 |
| Other | IEC C13 cord $5.99, 3D-printed split GPU duct ~$3 | ~$9 |
| **Total** | | **$294.47** |

Name: MI25 is Vega 10, Vega is the brightest star in Lyra. Hostname `lyra`.

Location: Vignesh's dorm, Mosher Hall, Texas A&M, built with his roommate Krish. Shared living space, so the noise bar is strict. Power cap decided: 140 W (~47% of the MI25's 300 W rating).

## Software plan

Details: [docs/architecture.md](docs/architecture.md) and [docs/lyra-software.md](docs/lyra-software.md).

| Where | Port | Role | Model (decided 2026-11-20) |
|---|---|---|---|
| GPU 0, slot 1 | 8080 | Main worker | Gemma 4 26B-A4B QAT Q4_0 (14.4 GB), 32K context, 1 slot. Fallback: GPT-OSS-20B MXFP4 |
| GPU 1, slot 3 | 8081 | Bulk worker, routing for friends and workflows | One Gemma 4 E4B Q8_0 (8.2 GB), 4 slots. Not two copies |
| CPU | 8082 | Embeddings for `lyrad` search | Qwen3-Embedding-0.6B Q8_0 (~640 MB, 32K context) |

GPU 0 go/no-go, on the card at 140 W, against GPT-OSS-20B ([docs/benchmarks.md](docs/benchmarks.md)). Gemma stays only if it loads with flash attention at 32K or more, gives correct output on fixed prompts, generates at least 25 tok/s and 70% of GPT-OSS's speed, reads prompts at 200 tok/s or more, and beats GPT-OSS on our tasks. Any miss: GPT-OSS-20B.

- Ubuntu Server 24.04, in-kernel amdgpu + Mesa RADV Vulkan. ROCm dropped MI25: no PyTorch, fine-tuning or vLLM.
- llama.cpp with `GGML_VULKAN=ON`, one `llama-server` per device, bound to localhost. llama-swap optional.
- No chat SLM on the CPU: too slow, and it takes cores and RAM the GPUs and services need.
- Front doors over Tailscale: LiteLLM `:4000` (API keys), `lyrad` `:8090` (MCP), Open WebUI `:3000`. No router ports opened.
- Friends: Funnel link or node sharing to Open WebUI, or a LiteLLM key. Per-person, rate-limited, revocable. Check TAMU rules on a public endpoint.
- Risk: 32K on GPU 0 needs Vulkan flash attention for Gemma 4's 512-wide heads on Vega. No Gemma 4 or GPT-OSS numbers exist for MI25 yet.

## Lyra software

One project in this repo, built and tested against a mock model (not yet run on hardware). Design: [docs/lyra-software.md](docs/lyra-software.md).

- `lyrad` (daemon): one Python service on lyra with one config, `lyra.toml`. MCP server, job queue with priorities, power, fan and quiet-hours control, config generator, `lyrad bench` / `lyrad eval`, status page.
- `lyrac` (client): Claude Code plugin with the MCP connection and a delegation skill. Any device, including friends'.

Decided 2026-11-20:

- `run` tool and `submit` with `execute`: code runs in a no-network Docker sandbox (rootless) with CPU ML libs. Owner only. No GPU ML: ROCm dropped the MI25.
- Workflows: repo watcher (reviews stay on Lyra, read via `reviews`; read-only GitHub token, owner only) and notes digest (folder path; source not picked yet).
- Eval: `lyrad eval` writes a blind A/B pack that Claude Code scores in a session. No API key.
- Auth: LiteLLM virtual keys with `lyra_class` metadata (owner, friends, background). `lyrad` calls models with the caller's key.
- Testing: mock provider only until Lyra exists. No model, llama.cpp or Docker image downloads on the laptop.

llama.cpp, LiteLLM, Open WebUI and Tailscale stay separate tools that `lyrad` configures.

## Known risks

- Cooling is the top risk (~280 W from two passive cards at the 140 W cap). Duct divider gives each card its own channel. Targets: junction < 95 C, memory < 85 C.
- Card 2 in slot 3 (x4) covers the front-panel headers. Set Above 4G Decoding and AC BACK = Always On in BIOS with one card in. Power on via PSU switch or smart plug.
- Avoid the B365M DS3H WIFI (one full-length slot).
- Fit: 267 mm card + ~40-45 mm duct + 2x 25 mm fans = ~360 mm of 366 mm. Measure first; fallback is one fan. PSU at the bottom, bottom fan mount left empty.
- Load ~350-400 W at the 140 W cap. Measure idle draw; old AMD cards may idle high.

## Setup order

BIOS with one card, Ubuntu, llama.cpp (Vulkan), one-card thermal test + GPU 0 go/no-go (Gemma 4 26B vs GPT-OSS-20B), card 2 + duct, models, `lyrad` + services + power cap, Tailscale, `lyrac` on devices, test from laptop.

## Purchases

Log every buy in [docs/purchases.md](docs/purchases.md): date, seller, item/shipping/tax, total paid. Cashback and promo credits go in its Credits table (status Pending or Confirmed) and are never subtracted from paid totals. Keep order numbers out of the repo (public on GitHub).

## Status (2026-11-20)

MI25 #1 of 2 bought 2026-11-18 ($81.18 paid, $50 promo confirmed), arriving Nov 21-28. Rest of the build on hold. "MI25 #1/#2" names the physical cards; "GPU 0/1" names roles. Krish is providing his old, functional motherboard, CPU and 16 GB DDR4; models expected Monday 2026-11-23. Check them against these (also in the spec); buy a B360M DS3H + i3-8100 bundle only if his board fails:

- mATX. The Q300L V3 does not take ATX.
- Two full-length x16 slots with one slot between them (positions 1 and 3), so two dual-slot cards fit.
- Above 4G Decoding in BIOS (MI25s need it; older boards may lack it).
- Video output from the CPU, or a spare GPU for setup. MI25s have no display outputs.
- AC power-loss restore (Always On).
- Any replacement board must match his CPU socket and RAM type (DDR3 vs DDR4).

## Review suggestions (2026-11-17, not yet decided)

- Test Linux fan control (it87 driver) on day one; fallback is a fixed BIOS fan speed.
- With tax, RAM, paste and a power meter, the original build lands at ~$499-515.

## Open work

- Duct CAD (two-channel, covers both card ends). Design from measured parts, not spec sheets.
- First run on hardware: `deploy/setup-lyra.sh`, then bench, eval and fan control on the real cards. None of it has run on Linux or an MI25 yet.
- Pin the llama.cpp ref and Docker image digests once a build passes the go/no-go.
- Pick the notes digest source. Add real eval samples to `lyrad/src/lyrad/evals/tasks.py`.

## Future work

- Delegation from Claude on phone or claude.ai: those run on Anthropic's servers and can't reach the tailnet, so the lyra MCP server would need a Funnel URL with proper sign-in (OAuth). Not in v1.

## Repo

| Path | Contents |
|---|---|
| `README.md` | Public overview |
| `docs/architecture.md` | System design: GPU roles, services, ports, request flows, security |
| `docs/lyra-software.md` | `lyrad` and `lyrac` design |
| `docs/benchmarks.md` | GPU 0 go/no-go procedure and results |
| `lyrad/` | Python package (uv). `cd lyrad && uv sync && uv run pytest`: mock provider and fake sysfs, no GPU or model needed. On Windows run the CLI as `uv run python -m lyrad.cli`; Application Control blocks the `lyrad.exe` shim |
| `lyrac/` | Claude Code plugin. `.claude-plugin/marketplace.json` makes the repo its marketplace |
| `deploy/` | `setup-lyra.sh` (Ubuntu 24.04, runs by step), `compose.yaml`, `sandbox/Dockerfile`. Shell files stay LF (`.gitattributes`) |

Specs are named `lyra-spec-vN.pdf`. Spec v2's software page predates the 2026-11-20 decisions (router plan); the docs above win until a v3. The schematic source is `docs/images/lyra-build-schematic.svg` (to scale, seen through the glass side, front on the right); its PNG is used in the README and on spec page 2.
