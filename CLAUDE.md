# CLAUDE.md

Agent context for Lyra-Server. Read first every session.

## Rules

- Commit messages: short to moderate length. No Claude co-author trailer or any other sign of Claude involvement.
- Notes and addenda to this file stay concise.

## Goal

A home AI server, reached from Vignesh's laptop, that offloads AI workloads and runs SLM workflows 24/7. Requirements:

- Under $500 total.
- Small and compact.
- Aesthetic (personal preference).
- Quiet: a hum under max load is the ceiling.
- Most important: runs real models in a split workflow (a router model and a worker model on separate GPUs).

## Current spec: v2 (2026-11-19)

Full spec: [docs/Lyra AI Box Specification v2.pdf](docs/Lyra%20AI%20Box%20Specification%20v2.pdf). Prices are live eBay, checked 2026-11-17 (PSU 2026-11-19). v2 swaps the PSU and uses the 140 W cap. Old versions go in `docs/archive-specs/`.

| Part | Choice | Price |
|---|---|---|
| GPUs | 2x AMD Radeon Instinct MI25 16 GB HBM2 (used, passive) | $149.98 |
| Board/CPU/RAM | Gigabyte B360M DS3H + i3-8100 + 8 GB DDR4 + stock cooler | $95.00 (offer $80, max $88) |
| PSU | Corsair TX750M 750 W Gold, used, all cables, 4x 6+2-pin (offer $38, max $40). Backup: EVGA SuperNOVA 750 G2, Houston, $47.60 shipped, no returns, confirm cables | $44.99 |
| Case | Lian Li A3-mATX-WD, black/wood, 26.3 L | $89.99 |
| SSD | SanDisk Z400s 256 GB, used | $24.95 |
| Fans | ARCTIC P12 Pro PST 5-pack: 2 in series on duct, 1 rear, 2 side | $24.59 |
| Other | IEC C13 cord $5.99, 3D-printed split GPU duct ~$3 | ~$9 |
| **Total** | | **$438.49** ($423.49 with board offer) |

Optional: +8 GB DDR4 ($25.95) for 16 GB total.

Name: MI25 is Vega 10, Vega is the brightest star in Lyra. Hostname `lyra`.

Location: Vignesh's dorm, Mosher Hall, Texas A&M, built with his roommate Krish. Shared living space, so the noise bar is strict. Power cap decided: 140 W (~47% of the MI25's 300 W rating).

## Software plan

- Ubuntu Server 24.04, in-kernel amdgpu + Mesa RADV Vulkan. ROCm dropped MI25, so no CUDA/ROCm: no PyTorch, fine-tuning or vLLM.
- llama.cpp with `GGML_VULKAN=ON`, one `llama-server` per GPU (OpenAI-compatible). llama-swap optional.
- GPU 0 (slot 1): `:8080` worker model (9-20B, e.g. GPT-OSS-20B MoE ~55 tok/s at 170 W). GPU 1 (slot 3): `:8081` router model (4B, ~50 tok/s).
- Access over Tailscale with `--api-key`. No router ports opened.
- Friend access (added 2026-11-17): unique HTTPS link via Tailscale Funnel to a gateway (Open WebUI for chat, LiteLLM for API keys). Per-person credentials generated and revoked at will, rate-limited. Funnel is the only public entry point. Check TAMU network rules on hosting a public endpoint from the dorm.
- systemd services, 140 W cap at boot via `power1_cap`, fan script ramps duct fans from GPU temp.

## Known risks

- Cooling is the top risk (~280 W from two passive cards at the 140 W cap). Duct divider gives each card its own channel. Targets: junction < 95 C, memory < 85 C.
- Card 2 in slot 3 (x4) covers the front-panel headers. Set Above 4G Decoding and AC BACK = Always On in BIOS with one card in. Power on via PSU switch or smart plug.
- Avoid the B365M DS3H WIFI (one full-length slot).
- Fit: 267 mm card + ~55 mm duct + 2x 25 mm fans = ~372 mm of 415 mm. PSU mounts sideways.
- Load ~350-400 W at the 140 W cap. Measure idle draw; old AMD cards may idle high.

## Setup order

BIOS with one card, Ubuntu, one-card thermal test, card 2 + duct, llama.cpp (Vulkan), models, services + power cap + fan script, Tailscale, test from laptop.

## Purchases

Log every buy in [docs/purchases.md](docs/purchases.md): date, seller, item/shipping/tax, total paid. Cashback and promo credits go in its Pending credits table and are never subtracted from paid totals. Keep order numbers out of the repo (public on GitHub).

## Status (2026-11-19)

GPU 1 of 2 bought 2026-11-18 ($81.18 paid). Rest of the build on hold. Krish's old motherboard, CPU and RAM may replace the board bundle (models not yet known). CPU and RAM are expected to be usable and at least i3-8100 / 8 GB tier. Buy a board only if his fails these checks:

- mATX. The A3-mATX case does not take ATX.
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
- Setup script.

## Repo

- `README.md`: public overview. Schematic image cropped from spec page 2 into `docs/images/` (labels updated for v2).
