# Lyra-Server

Lyra is a compact AI server I'm building with my roommate Krish in our dorm in Mosher Hall at Texas A&M, built around 2 AMD MI25 GPUs. Any of my devices, and my friends', can offload or delegate AI work to it over Tailscale, including Claude Code, which hands Lyra tasks as tools and checks the results. It also runs SLM workflows 24/7. Each GPU runs its own model: a main worker (Gemma 4 26B-A4B, a 26B mixture-of-experts) on one card and a bulk worker (Gemma 4 E4B, 4 parallel requests) on the other, with an embedding model (Qwen3-Embedding-0.6B) on the CPU for search. Each card is power-capped at ~47% of its 300 W rating (140 W) to keep noise and heat down. Token generation is bound by memory bandwidth rather than compute, so the cap keeps most of the performance.

- **Naming:** each MI25 runs a Vega 10 chip, and Vega is the brightest star in the constellation Lyra.
- **Criteria:** cheap (<$500), capable (24/7 split workflow on separate GPUs), compact, quiet, aesthetic
- **Status:** every part of the one-card build is bought: the first MI25, PSU, fans, power cord, SSD, an NZXT H5 Flow case and a CPU cooler ([purchase log](docs/purchases.md)). Krish supplies the board (an ATX MSI Z270 Gaming M5), an i7-6700K and 16 GB of RAM. The build starts after winter break on one MI25 running the big model, and the second card comes later: used MI25 prices have shot up recently, so I may stay on one GPU for a while. The software is built and tested against a mock model.

<details>
<summary><b>Problems I Faced, and What I Did</b></summary>

- **The board didn't fit the case.** I ordered a Cooler Master Q300L V3 before Krish's parts were confirmed. His board turned out to be ATX, and the Q300L only takes mATX. The order was cancelled before it shipped, and I switched to the NZXT H5 Flow and added the CPU cooler the 6700K needed. Lesson: confirm the parts you design around before buying the parts that depend on them.

- **A used PSU that didn't match its listing.** The eBay listing said Corsair TX750M (80 Plus Gold, semi-modular), but what arrived was the older TX750: 80 Plus Bronze, non-modular and about 15 years old ([box](docs/images/psu-tx750-box.webp), [unit](docs/images/psu-tx750-unit.webp)). I checked it against what Lyra needs: 750 W on a single 62 A 12 V rail is about twice the two-card load at the 140 W cap, and it has the four 6+2-pin PCIe plugs two MI25s take. So I offered the seller a $25 partial refund or a full return at their cost. They took the refund, which made it a 750 W PSU for $10.83 after tax. It was dusty, so I blew it out with an air duster. Since it's older, the thermal test watches its 12 V rail and noise.

- **Starting on one GPU instead of two.** Lyra starts on one MI25 and gets the second once that runs well. That spreads out the cost, and it lets me test the build on one card first (cooling, power draw, the PSU, and which model GPU 0 runs) before buying the second. Instead of hard-coding two cards, I added a single-GPU mode to the software: it detects how many cards are installed, sends bulk work to the one card, and switches to two-card mode by regenerating the config.

</details>

<details>
<summary><b>How It Stacks Up Against the Criteria</b></summary>

<p></p>

| Criterion | Goal | What I did |
|---|---|---|
| Cheap | Under $500 | Used MI25s at $74.99 each, a used SSD, a $10 used PSU, and Krish's board, CPU and RAM for free. $295.53 before tax, 59% of the budget. |
| Capable | Real models in a split workflow, 24/7 | Gemma 4 26B-A4B on one card for main work, Gemma 4 E4B on the other for bulk. Claude or the gateway routes, so no GPU runs a router model. |
| Compact | Fits in a dorm | A 45 L NZXT H5 Flow, since Krish's board is ATX. Bigger than I planned. |
| Quiet | A hum at max load | Cards capped at 140 W of 300 W (110 W in quiet hours), a split duct with its own fan channel per card, and fan curves run by `lyrad`. |
| Aesthetic | Clean and understated | Black mesh front, glass side, non-RGB fans and black cables. |

</details>

## Schematic

![Lyra build schematic](docs/images/lyra-build-schematic.png)

Two passive AMD Radeon Instinct MI25 cards (16 GB HBM2 each, 32 GB total) sit in an NZXT H5 Flow, an ATX mid-tower with a mesh front. A 3D-printed duct with a divider feeds each card its own airflow channel. Full parts list, prices and risks: [Lyra spec v4](docs/lyra-spec-v4.pdf). Check out the current spec on [PCPartPicker](https://pcpartpicker.com/list/MV4tNp). Earlier versions are in [docs/archive-specs](docs/archive-specs/).

- **sGPU (single GPU):** the starting build, one MI25 running the big model for all work ([spec v4-single](docs/lyra-spec-v4-single.pdf)).
- **dGPU (dual GPU):** the full build once card 2 is in, a main and a bulk model on separate cards ([spec v4](docs/lyra-spec-v4.pdf)).

## Functionality

```mermaid
flowchart LR
    CC["Claude Code on any device<br/>lyrac plugin"]
    A["Scripts, IDEs, agents"]
    F["Friends<br/>browser or API client"]
    subgraph Lyra["Lyra (always on)"]
        D["lyrad<br/>MCP tools, job queue"]
        GW["Gateway<br/>LiteLLM keys, Open WebUI"]
        G0["GPU 0<br/>main: Gemma 4 26B-A4B"]
        G1["GPU 1<br/>bulk: Gemma 4 E4B"]
        E["CPU<br/>embeddings: Qwen3-Embedding-0.6B"]
    end
    CC <--> D
    A <--> GW
    F <--> GW
    D <--> GW
    D <--> E
    GW <--> G0
    GW <--> G1
```

Each GPU runs its own `llama-server` (llama.cpp on Vulkan). Nothing reaches them directly: clients go through a gateway that holds per-person API keys, limits and logs.

- **Claude Code:** the `lyrac` plugin connects it to `lyrad`, Lyra's own service, as MCP tools. Claude can ask, submit long jobs, fan one prompt over many items, or point Lyra at a git repo instead of pasting files.
- **Other tools:** anything that speaks the OpenAI API uses Lyra's gateway with its own key.
- **Friends:** a unique link to Open WebUI for chat (Tailscale Funnel or node sharing), or an API key. Each person gets their own login or key, rate-limited and revocable.

No router ports are opened. GPU 0's model is chosen on paper and gets a go/no-go benchmark on the real card; if it fails, GPU 0 runs GPT-OSS-20B instead.

## Software

| Path | What it is |
|---|---|
| [software/lyrad](software/lyrad/) | The daemon: MCP server, job queue, sandbox, power/fan control, workflows, bench/eval |
| [software/lyrac](software/lyrac/) | Claude Code plugin: the MCP connection and a `lyra-delegate` skill |
| [software/deploy](software/deploy/) | Ubuntu setup script, Docker Compose file for LiteLLM and Open WebUI, sandbox image |

Install the plugin on any device with Tailscale and a Lyra key in `LYRA_API_KEY`:

```
/plugin marketplace add vignesh-nagarajan-vn/Lyra-Server
/plugin install lyrac@lyra
```

Develop `lyrad` with `uv sync` and `uv run pytest` in `software/lyrad/`. Tests need no models or GPUs.

Before Lyra, I built [Quarry-LDR](https://github.com/vignesh-nagarajan-vn/Quarry-LDR), a local deep-research pipeline that runs llama.cpp models on an 8 GB laptop GPU so Claude doesn't have to read 750K tokens of raw web text. Lyra takes the same idea, local models doing the bulk work, and moves it onto dedicated hardware that any of my devices can reach.

## Docs

| Doc | What it covers |
|---|---|
| [Architecture](docs/architecture.md) | GPU roles, models, services, ports, request flows, security |
| [Lyra software](docs/lyra-software.md) | Design of `lyrad` (server) and `lyrac` (Claude Code plugin) |
| [Benchmarks](docs/benchmarks.md) | GPU 0 go/no-go procedure and measured results |
| [Purchases](docs/purchases.md) | Every part bought, with credits |
| [Spec v4](docs/lyra-spec-v4.pdf) | Current parts list, prices, risks and software plan |
| [Archived specs](docs/archive-specs/) | Earlier spec versions |

## Repo Roadmap

```
Lyra-Server/
├── README.md          this page: what Lyra is, how it works, its software and docs
├── CLAUDE.md          working notes for Claude Code: spec, decisions, status, file map
├── .claude-plugin/    plugin marketplace, so any device can install lyrac from this repo
├── .github/           CI that lints and tests the software on every push
├── docs/              architecture, software design, benchmarks, specs, purchases
└── software/          everything that runs on Lyra or connects to it
    ├── lyrad/         daemon on Lyra: MCP tools, GPU job queue, sandbox, power and fans
    ├── lyrac/         Claude Code plugin that connects a device to lyrad and delegates
    └── deploy/        setup script that turns a fresh Ubuntu install into Lyra
```
