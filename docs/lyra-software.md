# Lyra software: lyrad and lyrac

Design for Lyra's own software. Not built yet. System context is in [architecture.md](architecture.md).

One project, two parts:

- **`lyrad`** (d for daemon): one Python service on Lyra. It is the server side of everything Lyra adds on top of llama.cpp, LiteLLM, Open WebUI and Tailscale.
- **`lyrac`** (c for client): a Claude Code plugin. It holds no code that runs on the device, only the connection to `lyrad` and instructions for Claude.

Third-party tools stay separate. `lyrad` configures them; it does not replace them.

## Planned layout

```
lyrad/                 Python package and systemd unit
  lyra.example.toml    the one config file, without secrets
lyrac/                 Claude Code plugin
  .claude-plugin/plugin.json
  .mcp.json            connection to lyrad, key from LYRA_API_KEY
  skills/delegate/     when to delegate and how to check results
.claude-plugin/marketplace.json   lets this repo act as a plugin marketplace
```

## lyrad

### MCP server

Streamable HTTP on `:8090`, tailnet only, bearer token required. Every tool that returns model output asks the model for a JSON schema and validates the result before returning it.

| Tool | Input | Output | Runs on |
|---|---|---|---|
| `ask` | prompt, optional context, optional schema | answer (sync, short tasks) | GPU 0 by default, GPU 1 if `fast` |
| `submit` | task, inputs or `repo` ref, optional schema, priority | job id | queue |
| `status` | job id | state, progress, ETA | |
| `result` | job id | structured output, model used, tokens, time | |
| `map` | prompt template, list of items, schema | one result per item | GPU 1, 4 slots in parallel |
| `repo` | git URL, branch or commit, paths | handle usable as input to other tools | Lyra disk |
| `search` | query, corpus handle | ranked chunks | CPU embeddings |
| `health` | none | temps, power, queue depth, loaded models, tok/s | |

`repo` exists so Claude never pastes large files: Lyra clones the ref itself and reads only what the task needs.

### Job queue and scheduler

- SQLite-backed queue that survives restarts.
- Priority classes: Vignesh, then friends, then background workflows. Higher classes go first; nothing already running is preempted.
- Per-person limits come from LiteLLM keys, so a key revoked there stops working in `lyrad` too.
- Results are kept for a set time, then cleared.

### Power, fans and quiet hours

- Sets `power1_cap` to 140 W per card at start.
- Drives the duct fans from GPU junction and memory temperature.
- Quiet hours (times in `lyra.toml`): lower power cap and fan ceiling. Bulk jobs slow down instead of getting loud.
- Fallback if Linux fan control fails: a fixed BIOS fan speed, and `lyrad` only manages power.

### Config generator

Reads `lyra.toml` and writes the launch settings for each `llama-server`, LiteLLM's model list and keys, and Open WebUI's connection. One place to change a model, port or limit.

### Bench and eval

- `lyrad bench`: runs `llama-bench` and a fixed long-prompt test for each candidate model at the current power cap, and records prompt and generation speed.
- `lyrad eval`: runs a set of real tasks on each candidate and has Claude score the outputs. Used for the GPU 0 go/no-go in [benchmarks.md](benchmarks.md) and for any later model swap.

### Status page

Small web page on the tailnet: temps, power, fan speed, queue, loaded models, recent speeds.

### Config sketch

```toml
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
device = "cpu"

[power]
cap_watts = 140
quiet_hours = "23:00-08:00"
quiet_cap_watts = 110

[priority]
order = ["owner", "friends", "background"]
```

Values are placeholders until the bench runs. `ctx` is the total for the server: `llama-server` splits it evenly across slots, so the generator passes it as `-c` unchanged.

## lyrac

A Claude Code plugin installed on any device that has Tailscale. Friends install the same plugin with their own key.

- **`.mcp.json`**: registers `lyrad` at `http://lyra:8090/mcp` with `Authorization: Bearer ${LYRA_API_KEY}`.
- **`delegate` skill**: tells Claude what to send to Lyra and what to keep, and to check Lyra's output before acting on it.

| Send to Lyra | Keep in Claude |
|---|---|
| Bulk extraction or classification (`map`) | Final decisions |
| Summaries of long logs or docs | Edits to the user's files |
| First drafts | Anything needing more than 32K of context at once |
| First-pass review of a repo ref | |

Install, once the plugin exists:

```
/plugin marketplace add vignesh-nagarajan-vn/Lyra-Server
/plugin install lyrac@lyra
```

## Build order

1. `lyrad bench` and `lyrad eval`, so the GPU 0 go/no-go is ready when the first card is.
2. Config generator and systemd units.
3. MCP server with `ask`, `submit`, `status`, `result`, `health`.
4. `lyrac` plugin and skill.
5. `map`, `repo`, `search`.
6. Scheduler priorities, quiet hours, status page.
