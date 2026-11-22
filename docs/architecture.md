# Lyra architecture

How Lyra's hardware, models and services fit together. Decided 2026-11-20. Hardware and prices are in the [spec](lyra-spec-v4.pdf); the design of Lyra's own software (`lyrad` and `lyrac`) is in [lyra-software.md](lyra-software.md).

## Goals

- Any device, mine or a friend's, can offload or delegate AI work to Lyra. Nothing heavy runs on the client.
- Claude Code can hand tasks to Lyra as tools and check the results.
- The most capable models that fit without a real quality loss: native 4-bit or quantization-aware (QAT) builds, no aggressive quants.
- Two models on separate GPUs. Claude, or the gateway, decides which one gets a task, so no GPU is spent on a router model.

## Compute roles

| Where | Role | Model | Size | Serving |
|---|---|---|---|---|
| GPU 0 (slot 1) | Main worker: one harder task at a time | Gemma 4 26B-A4B QAT Q4_0 (MoE, ~4B active) | 14.4 GB | `llama-server`, 32K context, 1 slot (64K with q8_0 KV cache) |
| GPU 1 (slot 4) | Bulk worker: many small tasks in parallel, routing for friends and workflows | Gemma 4 E4B Q8_0 | 8.2 GB | `llama-server`, 4 parallel slots |
| CPU | Embeddings for search and memory | Qwen3-Embedding-0.6B Q8_0 | ~640 MB | `llama-server --embedding` |

All GPU serving is llama.cpp on the Vulkan backend (Mesa RADV), since ROCm no longer supports the MI25. Each card is capped at 140 W.

**GPU 0 fallback.** Gemma 4 26B fits on paper but has not run on an MI25 yet. It stays only if it passes the go/no-go in [benchmarks.md](benchmarks.md); otherwise GPU 0 runs GPT-OSS-20B MXFP4 (12.1 GB, 128K context or 4 slots of 32K).

**Why one E4B copy, not two.** Generation is limited by memory bandwidth. One copy with 4 slots reads its weights once per step for all 4 requests, so it beats two copies on throughput and leaves room for Q8 instead of Q4.

**Why no chat model on the CPU.** On DDR4 a 2-3B model generates roughly 10-20 tok/s and reads prompts far slower, and it would take cores and RAM that the GPU servers and services need. The embedding model is small and fast enough on the CPU, and keeps that work off GPU 1.

### Memory budget, GPU 0 (16 GiB)

| Item | Gemma 4 26B-A4B QAT | GPT-OSS-20B (fallback) |
|---|---|---|
| Weights | 13.45 GiB | 11.3 GiB |
| Context cache per token | ~20 KiB (5 of 30 layers keep full context; the other 25 keep a 1,024-token window) | ~24 KiB (12 of 24 layers; the rest keep a 128-token window) |
| Left for context and buffers | ~1-1.5 GiB | ~3.5 GiB |
| Plan | 32K, 1 slot | 128K, or 4x 32K |

The 32K figure assumes llama.cpp's Vulkan flash attention handles Gemma 4's 512-wide global attention heads on Vega. Without it, the attention buffer grows by about 1 GiB at 32K and the context has to shrink.

## Services and ports

| Service | Port | Bound to | Purpose |
|---|---|---|---|
| `llama-server` GPU 0 | 8080 | localhost | Main worker |
| `llama-server` GPU 1 | 8081 | localhost | Bulk worker |
| `llama-server` CPU | 8082 | localhost | Embeddings |
| LiteLLM | 4000 | localhost, published to tailnet | OpenAI-compatible API for every client; per-person keys, budgets, rate limits, logs |
| `lyrad` | 8090 | localhost, published to tailnet | MCP server for Claude Code, job queue, status page |
| Open WebUI | 3000 | localhost, published to tailnet, plus Funnel for friends | Chat |
| LiteLLM's Postgres | 5432 | localhost | Keys and usage |

Every service binds to localhost. `tailscale serve` publishes the three front doors on the tailnet, so nothing listens on the dorm network. LiteLLM, Postgres and Open WebUI run in Docker Compose on the host network.

The model servers are never reached directly. Every client goes through LiteLLM, `lyrad` or Open WebUI, so keys, limits and priorities apply in one place. `lyrad` writes the config for all of these from one file, `lyra.toml`.

```mermaid
flowchart LR
    subgraph Clients
        CC["Claude Code on any device<br/>lyrac plugin"]
        API["Scripts, IDEs, agents"]
        FR["Friends<br/>browser or API"]
    end
    subgraph Lyra["Lyra (always on)"]
        D["lyrad :8090<br/>MCP, job queue, scheduler"]
        L["LiteLLM :4000<br/>keys, limits"]
        W["Open WebUI :3000"]
        G0["GPU 0 :8080<br/>Gemma 4 26B-A4B"]
        G1["GPU 1 :8081<br/>Gemma 4 E4B x4 slots"]
        E["CPU :8082<br/>Qwen3-Embedding-0.6B"]
    end
    CC -- "Tailscale, MCP" --> D
    API -- "Tailscale" --> L
    FR -- "Funnel or Tailscale" --> W
    FR -. "API key" .-> L
    W --> L
    D --> L
    D --> E
    L --> G0
    L --> G1
```

## Request flows

**Claude Code delegation.** The `lyrac` plugin points Claude Code at `lyrad` over Tailscale. Claude picks a tool: `ask` for a quick answer, `submit` for a long job, `map` to run one prompt over many items in parallel on GPU 1, `repo` to give Lyra a git ref instead of pasting files, `run` or `submit` with `execute` to run code in a sandbox. `lyrad` clones what it needs, queues the work, calls the model through LiteLLM with the caller's key and a JSON schema, and returns structured output. Claude checks the result before using it.

**API clients.** Anything that speaks the OpenAI API uses `http://lyra:4000/v1` with its own key. Model names in LiteLLM map to GPU 0 or GPU 1.

**Friends.** Open WebUI for chat, through a Tailscale Funnel link or Tailscale node sharing. API access through a LiteLLM key. Each person gets their own login or key, rate-limited and revocable.

**Background workflows.** A repo watcher reviews new commits and PRs on chosen GitHub repos, and a notes digest summarizes and indexes a notes folder. Both run inside `lyrad` at the lowest priority. Reviews stay on Lyra and are read through the `reviews` tool.

**Priority.** `lyrad` schedules Vignesh's jobs first, then friends, then background workflows. LiteLLM enforces per-key limits underneath.

## Security

- No router ports are opened. Tailscale is the private network; Funnel is the only public entry point, and it only exposes Open WebUI behind per-person logins.
- `lyrad` and LiteLLM require a bearer token or API key on every request, even on the tailnet.
- Secrets live in an env file on Lyra, never in this repo (it is public). The repo carries `.env.example` files only.
- A caller's key is kept in `lyrad`'s database (owner-only file) only while their job is queued or running. Key lookups are cached for a minute; when LiteLLM is down, nothing is cached and every request asks again.
- `lyrad` runs as the unprivileged `lyra` user. Cloned repos go in a scratch directory that is cleared on a schedule.
- Code from `run` and `execute` jobs runs in a throwaway container with no network, no capabilities, a read-only root and resource limits. Only the owner class can run code. Membership in the `docker` group is root-equivalent, so `lyra` uses rootless Docker.
- The GitHub token is read-only, scoped to chosen repos, and only used for the owner's requests and the repo watcher.
- The status page shows hardware and queue numbers only, no job contents.
- TAMU network rules on hosting a public endpoint from the dorm still need checking before Funnel goes live.

## Power, heat and noise

Both cards are capped at 140 W at boot (`power1_cap`; a udev rule lets the `lyra` user write it). `lyrad` ramps the duct and top fans from GPU temperature and applies quiet hours: a lower cap and fan ceiling at night, since Lyra lives in a shared dorm room. Targets: junction under 95 C, memory under 85 C.

## Future work

- Delegation from Claude on phone or claude.ai. Those run on Anthropic's servers and can't reach the tailnet, so `lyrad` would need a Funnel URL with OAuth sign-in.
- Speculative decoding on GPU 1 with Gemma 4 E4B's MTP drafter.
- A "big mode" through llama-swap that splits one larger model across both GPUs for overnight batch jobs.
