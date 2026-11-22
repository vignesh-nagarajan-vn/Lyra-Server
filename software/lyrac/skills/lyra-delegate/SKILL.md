---
name: lyra-delegate
description: Send work to Lyra, the user's home AI server (local models, reached through the lyra MCP tools). Use when the user mentions Lyra, or for large mechanical jobs whose input already lives on Lyra or is many small items (the same prompt over dozens of items, a pushed GitHub repo, datasets in /data, the user's notes, the repo watcher's reviews), and for long jobs to queue in the background. Not for ordinary coding subtasks, judgment calls, local or uncommitted files, or anything you can do in a few tool calls; use your own tools or a Claude subagent for those.
---

# Delegating to Lyra

Lyra runs small local models. They are much weaker and slower than you, and they see nothing on the user's machine. Delegate only when it saves the user's usage or your context and the result is easy to check.

## Before you delegate

Send it to Lyra only if all of these hold:

1. **The input is already on Lyra or is small.** Lyra reads only what you write into the tool call, a pushed GitHub repo (`repo`), `/data`, or the owner's notes. Writing a large file or log into `context`, `inputs` or `items` costs you more than reading it yourself. Never paste more than a few thousand tokens.
2. **The work is mechanical.** Extraction, classification, summaries, first-pass reviews, data crunching. Not decisions, design, or anything you will tell the user as fact without checking.
3. **You don't need the answer right away.** Lyra is slow. For anything longer than a short `ask`, `submit` or `map` it, keep working, and collect the result later.

If a subtask needs files or commands on this machine, use your own tools or a Claude subagent instead.

## Lyra's setup

Call `health` once per session before the first job. It shows `gpu_mode`:

- **sgpu** (one card): one model, one request at a time, 32K context. `map` items run one after another, so keep batches to tens of items, not hundreds.
- **dgpu** (two cards): **main** (stronger, one request at a time, 32K) plus **bulk** (`fast=true` and `map`, 4 requests in parallel, 16K each).

## Tools

| Tool | Use |
|---|---|
| `ask` | Synchronous, for short tasks. Blocks until done. `fast=true` uses the bulk model |
| `submit` | Queues a longer task and returns a job id. With `execute=true` (owner only) the model writes Python, runs it in a no-network sandbox and fixes it, up to 3 runs. Datasets are at `/data`, a repo handle at `/repo` |
| `map` | One prompt template containing `{item}` over a list of items. Returns a job id |
| `status`, `result`, `cancel` | Follow a job. Poll `status` every 10 to 30 seconds while doing other work, not in a tight loop |
| `repo` | Clone a GitHub URL at a branch, tag or commit and get a handle. Pass the handle and `paths` globs to `ask` or `submit` instead of pasting files. Only pushed code is visible |
| `search` | Semantic search over a repo handle or the owner's `notes`. The first search of a repo commit returns `state: indexing` and a job id: poll `status`, then search again |
| `run` | Run code you wrote yourself in the sandbox (owner only) |
| `reviews` | The repo watcher's latest commit and PR reviews (owner only) |
| `health` | GPU mode, temperatures, queue depth and loaded models |

## Writing the task

- Make it self-contained: goal, inputs, output format. Lyra sees nothing from this conversation.
- Pass a JSON `schema` whenever you will parse the result. Lyra validates its output and retries once.
- Ask for short output. Generation is the slowest part.
- Split big inputs into `map` items or `paths` globs rather than one oversized prompt.
- Never send keys, tokens or passwords.

## Checking results

- Spot-check `map` results: read a few items in full and look for an `error` field.
- Verify claims about code against the code before acting on them.
- Recompute numbers that matter, or have `execute` compute them.
- If Lyra is unreachable, slow or wrong, do the task yourself and tell the user in one line.
