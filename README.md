# Lyra-Server

Lyra is a compact AI server I'm building with my roommate Krish in our dorm in Mosher Hall at Texas A&M, built around 2 AMD Radeon Instinct MI25 GPUs. Any of my devices, and my friends', can offload or delegate AI work to it over Tailscale, including Claude Code, which hands Lyra tasks as tools and checks the results. It also runs SLM workflows 24/7. Each GPU runs its own model: a main worker (Gemma 4 26B-A4B, a 26B mixture-of-experts) on one card and a bulk worker (Gemma 4 E4B, 4 requests in parallel) on the other, with a small embedding model on the CPU. Each card is power-capped at ~47% of its 300 W rating (140 W) to keep noise and heat down. Token generation is bound by memory bandwidth rather than compute, so the cap keeps most of the performance.

- **Naming:** each MI25 runs a Vega 10 chip, and Vega is the brightest star in the constellation Lyra.
- **Criteria:** cheap (<$500), capable (24/7 split workflow on separate GPUs), compact, quiet, aesthetic
- **Status:** first MI25 bought ([purchase log](docs/purchases.md)). Krish is giving me his old board, CPU and 16 GB of DDR4; the rest waits until those pass the spec's checks. Lyra's software is designed, not built.

## Schematic

![Lyra build schematic](docs/images/lyra-build-schematic.png)

Two passive AMD Radeon Instinct MI25 cards (16 GB HBM2 each, 32 GB total) sit in a Cooler Master Q300L V3 case. A 3D-printed duct with a divider feeds each card its own airflow channel. Full parts list, prices and risks: [Lyra spec v2](docs/lyra-spec-v2.pdf). Earlier versions are in [docs/archive-specs](docs/archive-specs/).

## How it works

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
        E["CPU<br/>embeddings"]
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

## Docs

- [Architecture](docs/architecture.md): GPU roles, models, services, ports, request flows, security.
- [Lyra software](docs/lyra-software.md): design of `lyrad` (server) and `lyrac` (Claude Code plugin).
- [Benchmarks](docs/benchmarks.md): GPU 0 go/no-go and measured results.
- [Purchases](docs/purchases.md): every part bought.
