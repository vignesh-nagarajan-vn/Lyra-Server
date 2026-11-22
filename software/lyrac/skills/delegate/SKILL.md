---
name: delegate
description: Offload work to Lyra, a home AI server with two local models, through the lyra MCP tools. Use for bulk extraction or classification over many items, summaries of long logs or documents, first drafts, first-pass reviews of a git repo, and dataset analysis or small CPU experiments that need code to run. Keep final decisions and edits to the user's files in Claude.
---

# Delegating to Lyra

Lyra runs two local models behind the `lyra` MCP server:

- **main** (GPU 0): stronger, one request at a time, 32K tokens of context.
- **bulk** (GPU 1): smaller and faster, 4 requests in parallel, 16K tokens each.

With one card (sGPU mode, `health` shows `gpu_mode: sgpu`), bulk work runs on the main model instead: same tools, one request at a time, so keep `map` jobs smaller.

Lyra's models are weaker than you. Delegate work that is large, parallel or mechanical, then check what comes back before you rely on it.

## What to send and what to keep

| Send to Lyra | Keep yourself |
|---|---|
| The same prompt over many items (`map`) | Final decisions and anything you will tell the user as fact |
| Summaries of long logs, transcripts or docs | Edits to the user's files |
| First drafts of tests, docs, commit messages | Work that needs more than 32K tokens at once |
| First-pass review of a repo or diff | Anything that needs CUDA or a GPU ML framework |
| Dataset analysis and CPU experiments (`submit` with `execute`) | Secrets: never send keys, tokens or passwords |

## Tools

| Tool | Use |
|---|---|
| `ask` | Synchronous, for short tasks. `fast=true` uses the bulk model |
| `submit` | Queues a longer task and returns a job id. With `execute=true` (owner only) the main model writes Python, runs it in a no-network sandbox and fixes it, up to 3 runs. Datasets on Lyra are at `/data` |
| `map` | One prompt template containing `{item}` over a list of items, on the bulk model. Returns a job id |
| `status`, `result`, `cancel` | Follow a job. Poll `status` every 10 to 30 seconds, not in a tight loop |
| `repo` | Clone a GitHub URL at a branch, tag or commit and get a handle. Pass the handle and `paths` globs to `ask` or `submit` instead of pasting files |
| `search` | Semantic search over a repo handle or the owner's `notes`. The first search of a repo commit returns `state: indexing` and a job id: poll `status`, then search again |
| `run` | Run code you wrote yourself in the sandbox (owner only) |
| `reviews` | The repo watcher's latest commit and PR reviews (owner only) |
| `health` | Temperatures, queue depth and loaded models. Check it if calls are slow |

## How to delegate well

1. Write a self-contained task. Lyra sees nothing from this conversation, so include the goal, the inputs and the output format.
2. Pass a JSON `schema` whenever you will parse the result. Lyra validates its output against it.
3. Split big inputs. Use `map` over chunks or files rather than one oversized prompt.
4. Prefer `repo` handles over pasting code; they also keep the request small.

## Checking results

- Spot-check `map` results: read a few items in full and look for an `error` field on any item.
- Verify claims about code against the code itself before acting on them.
- Re-derive numbers that matter, or have `execute` compute them instead of trusting a model's arithmetic.
- If Lyra is unreachable or its answer is poor, do the task yourself and say so briefly.
