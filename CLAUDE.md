# CLAUDE.md

Agent context for Lyra-Server. Read first every session.

## Rules

- Commit messages: short to moderate length. No Claude co-author trailer or any other sign of Claude involvement.
- Notes and addenda to this file stay concise.
- This repo will be public. Never commit Vignesh's personal info: order numbers, shipping names or addresses, payment methods, card digits, gift card or account balances, or emails. Part prices and totals are fine.

## Goal

A home AI server that any of Vignesh's devices (and friends) can reach to offload and delegate AI work, including from Claude Code, and that runs SLM workflows 24/7. Nothing heavy runs on client devices. Requirements:

- Under $500 total.
- Small and compact.
- Aesthetic (personal preference).
- Quiet: a hum under max load is the ceiling.
- Most important: runs real models in a split workflow: a main worker and a bulk worker on separate GPUs. Claude (or the gateway) does the routing, so no GPU is spent on a router model.
- Model choice: the most capable models that fit without a real quality loss (native 4-bit or QAT, no aggressive quants).

## Current spec: v3 (2026-11-20)

Full spec: [docs/lyra-spec-v3.pdf](docs/lyra-spec-v3.pdf), built from [docs/lyra-spec-v3.html](docs/lyra-spec-v3.html) (print to PDF with headless Chrome). Prices checked 2026-11-17 to 2026-11-20: eBay live, Amazon through price trackers (camelcamelcamel). Rule: buy from Amazon when it matches or beats eBay and Newegg, then Newegg; prefer new when it costs about the same as used. v3 adds the current software plan and moves the fans, case and cord to Amazon. Old versions go in `docs/archive-specs/`.

| Part | Choice | Price |
|---|---|---|
| GPUs | 2x AMD Radeon Instinct MI25 16 GB HBM2 (used, passive) | $149.98 |
| Board/CPU/RAM | From Krish: his old, functional board, CPU and 16 GB DDR4 (models TBD) | $0.00 |
| PSU | Corsair TX750M 750 W Gold, used, all cables, 4x 6+2-pin. Bought 2026-11-20 for $35 ($37.89 with tax); check all cables on arrival | $35.00 |
| Case | Cooler Master Q300L V3 (Amazon B0GWK8BPG3, bought 2026-11-20, $44.37 with tax), 34.5 L (386 x 230 x 389 mm), 366 mm GPU, bottom PSU up to 200 mm, 140 mm rear fan included | $40.99 |
| SSD | Micron 1100 256 GB, used, SMART pass, no returns, accepts offers (Z400s sold). Backup: Lite-On LCS-256M6S, $27.99 shipped, 30-day returns. New 256 GB is $40+. $0 if Micro Center's new-customer free SSD coupon is running (unconfirmed, Houston store) | $25.75 |
| Fans | ARCTIC P12 Pro PST 5-pack, black, new, Amazon (B0DJDDCG4M, bought 2026-11-20, $19.58 with tax). 2 in series on the duct, 2 top exhaust, 1 spare. Plus the case's 140 mm rear exhaust | $18.09 |
| Other | Amazon Basics 6 ft C13 cord (B072BYGKZZ) $5.55 (bought 2026-11-20), 3D-printed split GPU duct ~$3 | ~$8.55 |
| **Total** | | **$278.36** |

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

Log every buy in [docs/purchases.md](docs/purchases.md): date, seller, item/shipping/tax, total paid. Cashback and promo credits go in its Credits table (status Pending or Confirmed) and are never subtracted from paid totals. No order numbers, addresses or payment methods (see Rules).

## Status (2026-11-20)

MI25 #1 of 2 bought 2026-11-18 ($81.18 paid, $50 promo confirmed), arriving Nov 21-28. PSU bought 2026-11-20 ($37.89 paid), arriving Nov 24-Dec 1. Case, fans and cord bought 2026-11-20 on Amazon, arriving Nov 25-30. $15 offer out on the Micron 1100 SSD. Still to buy: MI25 #2, SSD, duct print. "MI25 #1/#2" names the physical cards; "GPU 0/1" names roles. Krish is providing his old, functional motherboard, CPU and 16 GB DDR4; models expected Monday 2026-11-23. Check them against these (also in the spec); buy a B360M DS3H + i3-8100 bundle only if his board fails:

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
- First run on hardware: `software/deploy/setup-lyra.sh`, then bench, eval and fan control on the real cards. None of it has run on Linux or an MI25 yet.
- Pin the llama.cpp ref and Docker image digests once a build passes the go/no-go.
- Pick the notes digest source. Add real eval samples to `software/lyrad/src/lyrad/evals/tasks.py`.

## Future work

- Delegation from Claude on phone or claude.ai: those run on Anthropic's servers and can't reach the tailnet, so the lyra MCP server would need a Funnel URL with proper sign-in (OAuth). Not in v1.

## Repo map

Every tracked file. Update this tree when files are added, moved or removed.

```
Lyra-Server/
├── README.md                          public overview (has a short repo map)
├── CLAUDE.md                          this file
├── .gitattributes                     LF line endings; shell scripts must stay LF
├── .gitignore
├── .claude-plugin/
│   └── marketplace.json               plugin marketplace; must stay at the root
├── .github/workflows/
│   └── lyrad.yml                      CI for software/ (ruff, pytest, bash -n); must stay at the root
├── docs/
│   ├── architecture.md                GPU roles, models, services, ports, request flows, security
│   ├── lyra-software.md               lyrad and lyrac design
│   ├── benchmarks.md                  GPU 0 go/no-go procedure and results
│   ├── purchases.md                   purchase log and credits
│   ├── lyra-spec-v3.pdf               current spec: parts, prices, risks, software
│   ├── lyra-spec-v3.html              source for the v3 PDF
│   ├── archive-specs/
│   │   ├── lyra-spec-v1.pdf
│   │   └── lyra-spec-v2.pdf
│   └── images/
│       ├── lyra-build-schematic.svg   schematic source: to scale, glass side, front on the right
│       └── lyra-build-schematic.png   render used in the README and spec page 2
└── software/
    ├── lyrad/                         Python 3.12 package, uv
    │   ├── README.md
    │   ├── pyproject.toml
    │   ├── uv.lock
    │   ├── lyra.example.toml          the one config; copied to /etc/lyra/lyra.toml
    │   ├── .env.example               secret names; copied to /etc/lyra/lyra.env
    │   ├── src/lyrad/
    │   │   ├── __init__.py
    │   │   ├── cli.py                 check, serve, gen, bench, eval run|pack|report, key create|revoke
    │   │   ├── config.py              lyra.toml schema (pydantic, extra keys rejected)
    │   │   ├── generate.py            llama-server and lyrad units, litellm.yaml, openwebui.env
    │   │   ├── server.py              Starlette app: /mcp (MCP SDK 2.x), bearer auth, /status
    │   │   ├── tools.py               Lyra class: lanes, every tool's logic, job handlers
    │   │   ├── auth.py                Caller; LiteLLMAuth (/key/info) and StaticAuth (tests)
    │   │   ├── keys.py                LiteLLM /key/generate and /key/delete
    │   │   ├── providers.py           LiteLLMProvider, MockProvider, hash embeddings
    │   │   ├── structured.py          JSON parse, schema check, one retry
    │   │   ├── prompts.py             SYSTEM prompt, REVIEW_SCHEMA, DIGEST_SCHEMA
    │   │   ├── scheduler.py           Lane (priority semaphore) and Scheduler (job runner)
    │   │   ├── store.py               SQLite: jobs, reviews, notes, chunks, kv
    │   │   ├── repos.py               RepoManager: GitHub clones, handles, safe reads
    │   │   ├── search.py              chunking and cosine search
    │   │   ├── sandbox.py             DockerRunner (rootless, no network), LocalRunner (tests only)
    │   │   ├── hw.py                  hwmon sensors, PowerController, FanChip, quiet hours
    │   │   ├── workflows.py           RepoWatcher, NotesDigest
    │   │   ├── bench.py               server-timed pp512/tg128, long-prompt test, llama-bench option
    │   │   └── evals/
    │   │       ├── __init__.py
    │   │       ├── tasks.py           19 tasks in 6 sections, checks and rubrics
    │   │       └── runner.py          run, blind A/B pack, report
    │   └── tests/
    │       ├── conftest.py            example config, fake sysfs builder
    │       ├── test_config.py
    │       ├── test_generate.py
    │       ├── test_providers.py
    │       ├── test_store_scheduler.py
    │       ├── test_hw_bench.py
    │       ├── test_evals.py          gold answers must pass every check
    │       ├── test_tools.py
    │       ├── test_sandbox_power.py
    │       ├── test_workflows.py
    │       ├── test_auth_server.py    includes a full MCP round trip over HTTP
    │       └── test_plugin_keys.py    plugin files, skill vs tool names, setup script
    ├── lyrac/                         Claude Code plugin
    │   ├── .claude-plugin/plugin.json
    │   ├── .mcp.json                  http://lyra:8090/mcp, Bearer ${LYRA_API_KEY}
    │   └── skills/delegate/SKILL.md
    └── deploy/
        ├── setup-lyra.sh              Ubuntu 24.04 setup by step; executable bit set in git
        ├── compose.yaml               LiteLLM, Postgres, Open WebUI on host network
        └── sandbox/Dockerfile         lyra-sandbox image (CPU Python and ML libraries)
```

- Tests: `cd software/lyrad && uv sync && uv run pytest`. No GPU, model or Docker needed.
- On Windows run the CLI as `uv run python -m lyrad.cli`; Application Control blocks the `lyrad.exe` shim.
- Specs are named `lyra-spec-vN.pdf` with an `.html` source from v3 on; old PDFs go in `docs/archive-specs/`.
