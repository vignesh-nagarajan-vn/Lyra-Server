# CLAUDE.md

Agent context for Lyra-Server. Read first every session.

## Rules

- Commit messages: short to moderate length. No Claude co-author trailer or any other sign of Claude involvement.
- Notes and addenda to this file stay concise.
- Every commit also updates any docs it makes stale (this file, README, `docs/`, spec pages), in that same commit.
- README's "Problems I Faced, and What I Did" is for future employers: add notable problems and how they were handled, a few lines each.
- This repo will be public. Never commit Vignesh's personal info: order numbers, shipping names or addresses, payment methods, card digits, gift card or account balances, or emails. Part prices and totals are fine.

## Goal

A home AI server that any of Vignesh's devices (and friends) can reach to offload and delegate AI work, including from Claude Code, and that runs SLM workflows 24/7. Nothing heavy runs on client devices. Requirements:

- Under $500 total.
- Small and compact.
- Aesthetic (personal preference).
- Quiet: a hum under max load is the ceiling.
- Most important: runs real models in a split workflow: a main worker and a bulk worker on separate GPUs. Claude (or the gateway) does the routing, so no GPU is spent on a router model.
- Model choice: the most capable models that fit without a real quality loss (native 4-bit or QAT, no aggressive quants).

## Current spec: v4 (2026-11-21, updated 2026-11-30)

Full spec, two GPUs (dGPU): [docs/lyra-spec-v4.pdf](docs/lyra-spec-v4.pdf). Starting build, one GPU (sGPU): [docs/lyra-spec-v4-single.pdf](docs/lyra-spec-v4-single.pdf) ($217.54: one MI25, fans zip-tied to the card, no printed duct). Each is built from its `.html` (print to PDF with headless Edge or Chrome; pass a fresh `--user-data-dir` if Edge is already open, or it writes nothing; check page counts after: 2, 2, and 1 for the spec sheet). Prices checked 2026-11-17 to 2026-11-21: eBay live; Amazon and Newegg through PCPartPicker (Amazon blocks automated browsing and camelcamelcamel shows a bot check). Rule: buy from Amazon when it matches or beats eBay and Newegg, then Newegg; prefer new when it costs about the same as used. v4 swaps in Krish's ATX board, the NZXT H5 Flow and a CPU cooler. Old versions go in `docs/archive-specs/`.

PCPartPicker (reference): https://pcpartpicker.com/list/MV4tNp, linked from the README Schematic section and the spec sheet footer. 11 parts, $279.71: the table below minus the cord, SATA cables and tape; RAM listed as "2x 8GB DDR4 RAM". Permalinks are snapshots, so any edit to the list makes a new link: update all three places.

| Part | Choice | Price |
|---|---|---|
| GPUs | 2x AMD Radeon Instinct MI25 16 GB HBM2 (used, passive) | $149.98 |
| Board/CPU/RAM | From Krish: MSI Z270 Gaming M5 (ATX, LGA1151, Z270), Core i7-6700K (4C/8T, HD 530 for setup video), 16 GB DDR4 (2x 8 GB, confirmed 2026-11-30) | $0.00 |
| CPU cooler | Thermalright Assassin X 120 Refined SE (Amazon B09LHBFPJ6). Bought 2026-11-22 ($19.38 with tax). Needed: the 6700K shipped without one. TF4 paste included, so no separate paste. 148 mm tall, case allows 170 mm | $17.90 |
| PSU | Corsair TX750 (CMPSU-750TX, model 75-001309) 750 W, 80+ Bronze, non-modular, ~15 years old, used. Listed as a TX750M Gold. Bought 2026-11-20 for $35 ($37.89 with tax). Kept for a $25 partial refund ($27.06 with tax). Specs use the $10.00 pre-tax net ($10.83 with tax), like every other row; see Status | $10.00 |
| Case | NZXT H5 Flow (2024), black, non-RGB fans, CC-H52FB-01 (Amazon B0D2MK6NML). Bought 2026-11-22 ($64.94 with tax). ATX, 45 L (430 x 225 x 465 mm), 410 mm GPU, mesh front, bottom PSU, 120 mm front and rear fans included, top 2x 120/140. Replaces the Q300L V3 (mATX only; order cancelled 2026-11-21, not charged) | $59.99 |
| SSD | Micron 1100 256 GB, SATA 6 Gb/s, label M0DL002 (likely the firmware revision), used, SMART pass, no returns. Bought 2026-11-21 by $15 offer + $5.75 shipping ($22.46 with tax); run a SMART check on arrival | $20.75 |
| Fans | ARCTIC P12 Pro PST 5-pack, black, new, Amazon (B0DJDDCG4M, bought 2026-11-20, $19.58 with tax). 2 in series on the duct, 2 top exhaust, 1 spare. Plus the case's 120 mm front and rear fans | $18.09 |
| Other | Amazon Basics 6 ft C13 cord (B072BYGKZZ) $5.55 (bought 2026-11-20). Cable Matters 3-pack SATA III cable, 90 degree, black, 18 in $6.99, and Scotch 700 electrical tape $3.28 for the card-fan gaps (both bought 2026-11-22). 3D-printed split GPU duct ~$3 | ~$18.82 |
| **Total** | | **$295.53** |

Name: MI25 is Vega 10, Vega is the brightest star in Lyra. Hostname `lyra`.

Location: Vignesh's dorm, Mosher Hall, Texas A&M, built with his roommate Krish. Shared living space, so the noise bar is strict. Power cap decided: 140 W (~47% of the MI25's 300 W rating).

## Software plan

Details: [docs/architecture.md](docs/architecture.md) and [docs/lyra-software.md](docs/lyra-software.md).

| Where | Port | Role | Model (decided 2026-11-20) |
|---|---|---|---|
| GPU 0, slot 1 | 8080 | Main worker | Gemma 4 26B-A4B QAT Q4_0 (14.4 GB), 32K context, 1 slot. Fallback: GPT-OSS-20B MXFP4 |
| GPU 1, slot 4 | 8081 | Bulk worker, routing for friends and workflows | One Gemma 4 E4B Q8_0 (8.2 GB), 4 slots. Not two copies |
| CPU | 8082 | Embeddings for `lyrad` search | Qwen3-Embedding-0.6B Q8_0 (~640 MB, 8K context in `lyra.toml`) |

One-card phase (build after winter break, January 2027): only MI25 #1, in slot 1, running the big model (GPU 0's Gemma 4 26B or the GPT-OSS-20B fallback). No bulk worker; bulk jobs go to the same model. Card 2 and the E4B bulk worker come after about a month and a half of stable running on one card. That is the earliest: used MI25 16 GB prices shot up (2026-12-26), so Lyra may stay on one GPU for longer.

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
- GPU modes (2026-11-22): `[gpus] mode` = `auto` (default), `dgpu` or `sgpu`; `lyrad --gpus` overrides. Auto is sGPU with exactly one amdgpu card, else dGPU (no cards counts as dGPU). sGPU: no `llama-gpu1` unit; the bulk lane shares GPU 0's lane and model; LiteLLM still serves `lyra-bulk`, routed to GPU 0; health and `/status` show the mode. `lyrad gen` writes `llama-units` and `gpu-mode`, which `setup-lyra.sh` uses to enable the right units. Adding card 2: `setup-lyra.sh gen services`.

Decided 2026-11-20:

- `run` tool and `submit` with `execute`: code runs in a no-network Docker sandbox (rootless) with CPU ML libs. Owner only. No GPU ML: ROCm dropped the MI25.
- Workflows: repo watcher (reviews stay on Lyra, read via `reviews`; read-only GitHub token, owner only) and notes digest (folder path; source not picked yet).
- Eval: `lyrad eval` writes a blind A/B pack that Claude Code scores in a session. No API key.
- Auth: LiteLLM virtual keys with `lyra_class` metadata (owner, friends, background). `lyrad` calls models with the caller's key.
- Testing: mock provider only until Lyra exists. No model, llama.cpp or Docker image downloads on the laptop.

llama.cpp, LiteLLM, Open WebUI and Tailscale stay separate tools that `lyrad` configures.

## Known risks

- Cooling is the top risk (~280 W from two passive cards at the 140 W cap). Duct divider gives each card its own channel. Targets: junction < 95 C, memory < 85 C.
- Cards go in slots 1 and 4, the armored x16 slots (x8/x8 from the CPU; confirm in the manual), with one empty slot between. BIOS (MSI), with one card in: update first, Above 4G memory on (Settings > Advanced > PCI Subsystem), Restore after AC Power Loss = Power On, Initiate Graphic Adapter = IGD. Power on via PSU switch or smart plug.
- Vulkan device names: Mesa also exposes the 6700K's HD 530, so `Vulkan0` may not be the MI25. After the llama step, check `llama-server --list-devices` and set `device` in `[gpu0]`/`[gpu1]` to the MI25(s), then `gen services`. Both modes.
- Right-angle SATA ports on the board's front edge sit by the card ends and duct. Use a port the duct does not block. Leave the M.2 slot under card 2 empty.
- RAM: 16 GB (Krish's 2x 8 GB). Sandbox memory `auto` (default) is half of RAM but leaves 5.5 GiB for the rest (~2 GiB on 8 GB, ~7.75 on 16 GB). `setup-lyra.sh swap` makes sure there is 4 GiB of swap, with swappiness 10.
- Fit: 267 mm card + ~40-45 mm duct + 2x 25 mm fans = ~360 mm of the H5 Flow's 410 mm, so the included front fan still fits. Measure first. PSU at the bottom.
- Load ~350-400 W at the 140 W cap (~200 W with one card). Measure idle draw; old AMD cards may idle high.
- Old PSU: the TX750 is ~15 years old with no warranty. In the thermal test, watch the board's +12 V reading (ATX allows 11.4 V minimum), fan noise and coil whine, with one card and again with two. Replace it if any of those is off.
- Breaks: Lyra may run unattended for weeks. Check that dorm power and Ethernet stay on, and keep remote access (Tailscale, SSH). `setup-lyra.sh watchdog` turns on a hardware watchdog (iTCO, else the Nuvoton chip) so a kernel or systemd freeze reboots Lyra by itself. It does not catch a GPU hang with Linux still up; a smart plug would (optional, not bought).

## Setup order

BIOS with one card, Ubuntu, llama.cpp (Vulkan), one-card thermal test + GPU 0 go/no-go (Gemma 4 26B vs GPT-OSS-20B), models, `lyrad` + services + power cap, Tailscale, `lyrac` on devices, test from laptop, run on one card for about a month and a half. Then MI25 #2 in slot 4, the split duct and the bulk worker.

## Purchases

Log every buy in [docs/purchases.md](docs/purchases.md): date, seller, item/shipping/tax, total paid. Cashback and promo credits go in its Credits table (status Pending or Confirmed) and are never subtracted from paid totals. No order numbers, addresses or payment methods (see Rules).

## Status (2026-12-09)

MI25 #1 of 2 bought 2026-11-18 ($81.18 paid, $50 promo confirmed), delivered 2026-11-23. PSU bought 2026-11-20 ($37.89 paid), arriving Nov 30. Fans and cord bought 2026-11-20 on Amazon, arriving Nov 25. Micron 1100 SSD bought 2026-11-21 ($22.46 paid), arriving Nov 30. Case, cooler, SATA cable and tape bought 2026-11-22 on Amazon ($95.44 paid), arriving Nov 30. Total paid so far $262.56. "MI25 #1/#2" names the physical cards; "GPU 0/1" names roles.

Picked up 2026-11-30: MI25, SSD, fans, cooler, cord and SATA cables all fine. The case had not arrived yet.

PSU not as described (found 2026-11-24, confirmed 2026-11-30): the eBay listing says TX750M, but the unit is the older Corsair TX750 (label CMPSU-750TX, model 75-001309, non-modular, 80+ Bronze, ~15 years old). Settled 2026-11-30: the seller accepted a $25 partial refund ($27.06 with tax, confirmed 2026-11-30, in purchases.md Credits). Run a paperclip test soon, while the return window (through 2026-12-31) is still open. The unit has 4x 6+2-pin PCIe plugs (box and unit checked), enough for two MI25s. Its only loose part is a dual 6-pin to single 8-pin PCIe adapter: not needed (the native 6+2-pin plugs cover both cards), keep it as a spare and don't use it. Blown out with an air duster 2026-12-09; a few dust bunnies remain inside. Don't open it (mains capacitors).

Krish's parts (known 2026-11-21, RAM updated 2026-11-30): MSI Z270 Gaming M5, i7-6700K, 16 GB DDR4 (2x 8 GB). Krish left them at home, so the build and first tests wait until after winter break (January 2027). They pass every check except form factor: the board is ATX and the Q300L V3 takes mATX only. The Q300L order was cancelled by the seller on 2026-11-21, no charge. Power the board, CPU and RAM on the motherboard box first: BIOS update, memtest.

The one-card build has every part once the case arrives. Optional: more zip ties if the case's are too short for the card fans. Borrow for setup: screwdriver, monitor and cable, USB keyboard, 8 GB+ USB stick. Smart plug: optional (2026-11-22), the hardware watchdog covers freezes. Duct print comes with card 2. MI25 #2: after about a month and a half of stable running on one card.

## Review suggestions (2026-11-17, not yet decided)

- Test Linux fan control on day one (nct6775 driver: MSI uses a Nuvoton Super I/O; confirm the chip name in `/sys/class/hwmon/*/name`); fallback is a fixed BIOS fan speed.
- With tax, RAM, paste and a power meter, the original build lands at ~$499-515.

## Open work

- Duct CAD (two-channel, covers both card ends, cards in slots 1 and 4). Design from measured parts, not spec sheets.
- sGPU on hardware: check auto-detection picks sGPU with one card, and that `lyra-bulk` answers through GPU 0. With card 2: rerun `gen services` and confirm dGPU.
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
│   ├── purchases.md                   purchase log, credits, budget pie chart
│   ├── lyra-spec-v4.pdf               current spec: parts, prices, risks, software
│   ├── lyra-spec-v4.html              source for the v4 PDF
│   ├── lyra-spec-v4-single.pdf        single-GPU starting build
│   ├── lyra-spec-v4-single.html       source for the v4-single PDF
│   ├── lyra-spec-sheet.pdf            one-page public spec sheet (no personal info)
│   ├── lyra-spec-sheet.html           source for the spec sheet PDF
│   ├── archive-specs/
│   │   ├── lyra-spec-v1.pdf
│   │   ├── lyra-spec-v2.pdf
│   │   └── lyra-spec-v3.pdf
│   └── images/
│       ├── lyra-build-schematic.py    writes the SVG: isometric, 0.9 px/mm, part positions in mm
│       ├── lyra-build-schematic.svg   schematic: to scale, glass side, front on the right
│       ├── lyra-build-schematic-single.svg  single-GPU schematic (--single)
│       ├── lyra-build-schematic-single.png
│       ├── psu-tx750-box.webp         photos of the PSU as received (README Problems)
│       ├── psu-tx750-unit.webp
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
    │   └── skills/lyra-delegate/SKILL.md
    └── deploy/
        ├── setup-lyra.sh              Ubuntu 24.04 setup by step; executable bit set in git
        ├── compose.yaml               LiteLLM, Postgres, Open WebUI on host network
        └── sandbox/Dockerfile         lyra-sandbox image (CPU Python and ML libraries)
```

- Tests: `cd software/lyrad && uv sync && uv run pytest`. No GPU, model or Docker needed.
- On Windows run the CLI as `uv run python -m lyrad.cli`; Application Control blocks the `lyrad.exe` shim.
- Schematic: `python docs/images/lyra-build-schematic.py docs/images/lyra-build-schematic.svg`, then a 2x Edge screenshot at 1577x860 for the PNG.
- Specs are named `lyra-spec-vN.pdf` with an `.html` source from v3 on; old PDFs go in `docs/archive-specs/`.
