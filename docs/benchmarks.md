# Benchmarks

Measured results on Lyra's own MI25s go here. Nothing has run yet.

## GPU 0 go/no-go: Gemma 4 26B-A4B QAT vs GPT-OSS-20B

Run during the one-card test, on the real card, at the 140 W cap, same llama.cpp build for both models.

Gemma 4 26B-A4B QAT stays on GPU 0 only if every check passes. Any miss means GPU 0 runs GPT-OSS-20B.

| # | Check | Pass |
|---|---|---|
| 1 | Loads with flash attention on | At 32K context or more |
| 2 | Correct output | Fixed test prompts give coherent, correct answers |
| 3 | Generation speed | At least 25 tok/s and at least 70% of GPT-OSS's speed |
| 4 | Prompt speed | At least 200 tok/s |
| 5 | Quality | Beats GPT-OSS on our own task set (`lyrad eval`) |

Also record VRAM used at full context, GPU junction and memory temperature after 30 minutes of load, and power draw at the wall.

### How to run it

For each model, start GPU 0's `llama-server` with that model (`model` or `fallback` in `lyra.toml`, then `lyrad gen` and restart the unit), then:

```
lyrad bench gpu0 --label gemma-26b
lyrad eval run --model lyra-main --label gemma-26b
```

Repeat with `--label gpt-oss-20b`. Then build a blind pack from the two eval runs and have Claude Code score it:

```
lyrad eval pack <gemma run dir> <gpt-oss run dir>
```

Open a Claude Code session in the pack folder and ask it to follow `JUDGE.md`. It writes `scores.json` without knowing which model is A or B. Then:

```
lyrad eval report <pack dir>
```

Check 2 uses the automatic checks from both eval runs; check 5 uses the report's overall score.

### Results

| Model | Context | FA | pp512 (tok/s) | tg128 (tok/s) | 32K prompt (s) | VRAM (GiB) | Eval score | Pass |
|---|---|---|---|---|---|---|---|---|
| Gemma 4 26B-A4B QAT Q4_0 | | | | | | | | |
| GPT-OSS-20B MXFP4 | | | | | | | | |

## GPU 1 and CPU

| Model | Device | Slots | pp512 (tok/s) | tg128 per slot (tok/s) | Total tok/s, 4 slots |
|---|---|---|---|---|---|
| Gemma 4 E4B Q8_0 | GPU 1 | 4 | | | |
| Qwen3-Embedding-0.6B Q8_0 | CPU | | | | |

## Reference numbers

The only published MI25 Vulkan result: Llama 2 7B Q4_0, pp512 439 tok/s, tg128 54.7 tok/s, llama.cpp build 2739a71 (January 2025), stock power. From the [llama.cpp Vulkan scoreboard](https://github.com/ggml-org/llama.cpp/discussions/10879). Newer builds should be faster; the 140 W cap costs some speed, mostly in prompt processing.
