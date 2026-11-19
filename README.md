# Lyra-Server

Lyra is a compact AI server I'm building with my roommate Krish in our dorm in Mosher Hall at Texas A&M, built around 2 AMD Radeon Instinct MI25 GPUs. My laptop offloads AI work to it over Tailscale, and it runs SLM workflows 24/7 as a split pipeline: a fast router SLM (Gemma 4 E4B, ~4B) on one GPU and a larger worker model (GPT-OSS-20B, a 20B mixture-of-experts) on the other. Each card is power-capped at ~47% of its 300 W rating (140 W) to keep noise and heat down. Token generation is bound by memory bandwidth rather than compute, so the cap keeps most of the performance.

- **Naming:** each MI25 runs a Vega 10 chip, and Vega is the brightest star in the constellation Lyra.
- **Criteria:** cheap (<$500), capable (24/7 split workflow on separate GPUs), compact, quiet, aesthetic
- **Status:** first MI25 bought ([purchase log](docs/purchases.md)); Krish is giving me his old motherboard, CPU and 16 GB of DDR4, and the rest is on hold until I check them against the spec's criteria.

## Schematic

![Lyra build schematic](docs/images/lyra-build-schematic.png)

Two passive AMD Radeon Instinct MI25 cards (16 GB HBM2 each, 32 GB total) sit in a Cooler Master Q300L V3 case. A 3D-printed duct with a divider feeds each card its own airflow channel. Full parts list, prices and risks: [Lyra AI Box Specification v2](docs/Lyra%20AI%20Box%20Specification%20v2.pdf). Earlier versions are in [docs/archive-specs](docs/archive-specs/).

```mermaid
flowchart LR
    F["Friends<br/>browser or API client<br/>unique HTTPS link (Funnel)"]
    A["My laptop or PC<br/>agents, scripts, IDE<br/>Tailscale (private)"]
    subgraph Lyra["Lyra (always on)"]
        GW["Gateway<br/>per-user logins, API keys"]
        G1["GPU 1 · :8081<br/>router: Gemma 4 E4B"]
        G0["GPU 0 · :8080<br/>worker: GPT-OSS-20B"]
    end
    F <--> GW
    GW <--> G1
    GW <--> G0
    A <---> G1
    A <---> G0
```

Each GPU runs its own `llama-server` (llama.cpp on Vulkan), which exposes an OpenAI-compatible API. My devices reach them directly at `http://lyra:8080/v1` and `:8081` over Tailscale.

Friends get a unique HTTPS link (Tailscale Funnel) to a gateway on Lyra, e.g. Open WebUI for chat and LiteLLM for API keys. I generate a username and passcode or an API key per person when needed and revoke it when they're done. The gateway rate-limits their jobs and passes them to the two GPUs. No router ports are opened: the Funnel link is the only public entry point, and it sits behind those per-user logins.
