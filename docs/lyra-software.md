# Lyra software: lyrad and lyrac

Design for Lyra's own software. Built and tested against a mock model; not yet run on the hardware. System context is in [architecture.md](architecture.md).

One project, two parts:

- **`lyrad`** (d for daemon): one Python service on Lyra. It is the server side of everything Lyra adds on top of llama.cpp, LiteLLM, Open WebUI and Tailscale.
- **`lyrac`** (c for client): a Claude Code plugin. It holds no code that runs on the device, only the connection to `lyrad` and instructions for Claude.

Third-party tools stay separate. `lyrad` configures them; it does not replace them.

## Layout

```
software/
  lyrad/                       Python package (uv project)
    lyra.example.toml          the one config file, without secrets
    .env.example               secret names, no values
    src/lyrad/
      config.py                lyra.toml schema
      generate.py              llama-server units, LiteLLM and Open WebUI config
      providers.py             LiteLLM client and the mock provider
      structured.py            JSON schema output and validation
      store.py                 SQLite: jobs, reviews, notes, search index
      scheduler.py             priority lanes and the job runner
      auth.py                  bearer tokens to people and priority classes
      tools.py                 MCP tools
      server.py                HTTP app: MCP, auth, status page
      repos.py, search.py      repo handles and embeddings search
      sandbox.py               the run tool's container
      hw.py                    power cap, fans, quiet hours
      workflows.py             repo watcher and notes digest
      bench.py, evals/         go/no-go tooling and the eval task set
      keys.py                  `lyrad key create|revoke` for per-person LiteLLM keys
    tests/
  lyrac/                       Claude Code plugin
    .claude-plugin/plugin.json
    .mcp.json                  connection to lyrad, key from LYRA_API_KEY
    skills/lyra-delegate/      when to delegate and how to check results
  deploy/                      setup-lyra.sh, compose.yaml, sandbox/Dockerfile
.claude-plugin/marketplace.json   at the repo root, where Claude Code looks for it
.github/workflows/lyrad.yml       CI for software/, at the root where GitHub looks for it
```

## lyrad

### MCP server

Streamable HTTP at `/mcp` on `:8090`, bound to localhost and published on the tailnet by `tailscale serve`. Every request needs a bearer token. Tools that return model output ask the model for a JSON schema and validate the result, with one retry, before returning it.

| Tool | Input | Output | Runs on |
|---|---|---|---|
| `ask` | prompt, optional context, repo handle and paths, schema, `fast` | answer (sync, short tasks) | GPU 0, or GPU 1 if `fast` |
| `submit` | task, inputs or repo handle, schema, `execute` | job id | queue |
| `status` | job id | state, progress | |
| `result` | job id | output, model used, tokens, time | |
| `cancel` | job id | whether it was cancelled | |
| `map` | prompt template with `{item}`, items, schema | job id; `result` has one entry per item | GPU 1, 4 slots in parallel |
| `repo` | git URL, branch or commit | handle and file list | Lyra disk |
| `search` | query, corpus (`notes` or a repo handle) | ranked chunks; the first search of a repo commit returns an index job id instead | CPU embeddings |
| `run` | code or command, files, repo handle | stdout, stderr, exit code, output files | sandbox |
| `reviews` | repo, limit | repo watcher reviews | |
| `health` | none | temps, power, fans, queue depth, models | |

`repo` exists so Claude never pastes large files: Lyra clones the ref itself and reads only what the task needs.

`submit` with `execute` turns a task into a code loop: the main model writes Python, the sandbox runs it, and the model sees the output and can fix and rerun it (up to 3 runs) before writing its answer. This covers datasets too large for any context and small ML or math experiments on the CPU.

### People and priority

- Every person gets a LiteLLM virtual key with `lyra_class` (`owner` or `friends`) in its metadata. `lyrad` checks a bearer token against LiteLLM and caches the answer for a minute, so a key revoked in LiteLLM stops working in `lyrad` too.
- `lyrad` calls the models with the caller's own key, so LiteLLM's per-key budgets, rate limits and logs cover delegated work.
- Background workflows use their own key in class `background`.
- Owner-only: `run`, `submit` with `execute`, private repos (the GitHub token is never used for friends), the `notes` corpus and `reviews`.

### Scheduler

- One lane per model server, sized to its slots: main 1, bulk 4, embeddings 1. Every model call waits for a slot in its lane.
- Waiting calls are served by class (owner, then friends, then background), then by arrival. Nothing already running is preempted.
- Jobs live in SQLite and survive restarts; a job that was running when `lyrad` stopped goes back to the queue. The caller's key is stored with the job until it ends, so a requeued job still runs under that key.
- Repo search embeds a repo (up to 1M characters) in an index job, once per commit and one job per handle at a time. `search` returns the job id while it runs.
- Finished jobs and cloned repos are cleared after `retention_hours`.

### Sandbox (`run`)

Each run is a fresh Docker container: no network, all capabilities dropped, no new privileges, read-only root filesystem, CPU, memory, process and time limits. The memory limit defaults to `auto`: half of RAM, but always leaving 5.5 GiB for the OS and services (~2 GiB on 8 GB, ~7.75 GiB on 16 GB), and the container never swaps. Code runs as root inside the container, which rootless Docker maps to the unprivileged `lyra` user on the host; only `/work` and a 512 MB `/tmp` are writable. The job's scratch folder is mounted at `/work`; a repo handle is mounted read-only at `/repo`; the datasets folder on Lyra is mounted read-only at `/data`. The image has Python with numpy, pandas, scipy, scikit-learn, matplotlib and CPU PyTorch. Datasets reach Lyra by copying them into the datasets folder (scp or Taildrop).

### Workflows (24/7, background class)

- **Repo watcher.** Polls the listed repos for new commits and changed open PRs, and reviews each diff on the main model. Reviews are read through the `reviews` tool. Nothing is posted to GitHub.
- **Notes digest.** Watches a folder (source still to be picked; it can be a synced Obsidian vault or a cloned repo). Changed files get a summary and key terms from the bulk model and are indexed for `search` under the `notes` corpus.

### Power, fans and quiet hours

- Sets `power1_cap` per card at start and checks it every tick.
- Fan duty is the higher of a junction curve and a memory curve, applied to the duct and top fans' PWM channels.
- Quiet hours lower the power cap and the fan ceiling. Bulk jobs slow down instead of getting loud.
- Over the hard limits (junction 100 C or memory 90 C), quiet hours are ignored: fans go to 100% and the cap drops to its minimum.
- If Linux fan control fails, `[fans] enabled = false` leaves the fans to a fixed BIOS speed and `lyrad` manages power only.

### Config generator

`lyrad gen` reads `lyra.toml` and writes a systemd unit for each `llama-server` and for `lyrad`, LiteLLM's model list (`lyra-main`, `lyra-bulk`, `lyra-embed`), and Open WebUI's environment. One place to change a model, port or limit.

**GPU modes.** `[gpus] mode` is `auto` (default), `dgpu` or `sgpu`. Auto picks sGPU when exactly one amdgpu card is present and dGPU otherwise; `lyrad --gpus sgpu|dgpu` overrides it. In sGPU there is no `llama-gpu1` unit: the bulk lane shares GPU 0's lane, model and slot, and LiteLLM routes `lyra-bulk` to GPU 0, so clients and keys stay the same. `health` and `/status` show the mode. After adding or removing a card, run `setup-lyra.sh gen services`.

### Bench and eval

- `lyrad bench`: runs `llama-bench` (pp512, tg128) and a long-prompt test against the running server, and records speeds, VRAM, temperatures and power as JSON plus a row for [benchmarks.md](benchmarks.md).
- `lyrad eval run`: runs the task set on one model. Each task has automatic checks (known answers, required terms) and a rubric.
- `lyrad eval pack`: pairs two runs into a blind A/B pack with the rubrics. Claude Code scores the pack in a session, so no API key is needed.
- `lyrad eval report`: unblinds the scores and prints per-section and overall results for the go/no-go.

The task set covers code review and repo questions (Python, TypeScript, C), drafting, long-text summaries, data analysis, ML and math, and the two workflows. Real samples from Vignesh's work get added over time.

### Status page

`/status` on the same port: temps, power, fan duty, quiet hours, queue depth and loaded models. It shows no job contents or reviews, since friends on the tailnet can reach it.

### Config sketch

Full example: [software/lyrad/lyra.example.toml](../software/lyrad/lyra.example.toml).

```toml
[gpus]
mode = "auto"     # sgpu with one card, dgpu with two; or force "sgpu" / "dgpu"

[gpu0]
model = "gemma-4-26B-A4B-it-qat-q4_0.gguf"
fallback = "gpt-oss-20b-MXFP4.gguf"
ctx = 32768
slots = 1

[gpu1]
model = "gemma-4-E4B-it-Q8_0.gguf"
ctx = 65536       # 16K per slot
slots = 4

[embeddings]
model = "Qwen3-Embedding-0.6B-Q8_0.gguf"

[power]
cap_watts = 140
quiet_hours = "23:00-08:00"
quiet_cap_watts = 110
```

Values are placeholders until the bench runs. `ctx` is the total for the server: `llama-server` splits it evenly across slots, so the generator passes it as `-c` unchanged.

### Testing

Until Lyra exists, every test runs against a mock provider: no model, llama.cpp build or Docker image is needed. The mock returns schema-valid JSON and deterministic embeddings, the sandbox has a local test runner, and power and fan control run against a fake sysfs tree. Behavior on the real cards gets checked during setup.

## lyrac

A Claude Code plugin installed on any device that has Tailscale. Friends install the same plugin with their own key.

- **`.mcp.json`**: registers `lyrad` at `http://lyra:8090/mcp` with `Authorization: Bearer ${LYRA_API_KEY}`.
- **`lyra-delegate` skill**: tells Claude when Lyra is worth it (input already on Lyra or small, mechanical work, no rush), what to keep, and to check Lyra's output before acting on it.

| Send to Lyra | Keep in Claude |
|---|---|
| Bulk extraction or classification (`map`) | Final decisions |
| Summaries of long logs or docs | Edits to the user's files |
| First drafts and first-pass reviews of a repo ref | Anything needing more than 32K of context at once |
| Dataset analysis and CPU experiments (`submit` with `execute`) | Work needing a GPU framework such as PyTorch on CUDA |

Install:

```
/plugin marketplace add vignesh-nagarajan-vn/Lyra-Server
/plugin install lyrac@lyra
```

## Build order

1. Config schema and generator.
2. Model client with the mock, job queue, `lyrad bench` and `lyrad eval`.
3. MCP server and tools, sandbox, power and fans, workflows, status page.
4. `lyrac` plugin and skill, Ubuntu setup script.
5. On Lyra: real-card bench, eval, fan control check, then tune `lyra.toml`.
