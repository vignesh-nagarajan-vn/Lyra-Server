"""`lyrad eval`: run the task set, build a blind A/B pack for Claude Code, report the scores."""

from __future__ import annotations

import json
import random
import re
import statistics
import time
from pathlib import Path
from typing import Any

from ..prompts import SYSTEM
from ..providers import Provider, ProviderError
from ..structured import StructuredOutputError, structured_chat
from .tasks import TASKS, Check, Task


def _field(data: Any, path: str) -> Any:
    cur = data
    for part in path.split(".") if path else []:
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def _as_text(v: Any) -> str:
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def run_check(check: Check, text: str, data: Any) -> bool:
    if check.path:
        if data is None:
            return False
        value = _field(data, check.path)
        if value is None:
            return False
    else:
        value = text
    if check.kind == "regex":
        return re.search(str(check.arg), _as_text(value), re.I | re.S) is not None
    if check.kind == "equals":
        def norm(x: Any) -> str:
            return re.sub(r"[\s,$]", "", str(x)).lower()
        return norm(value) == norm(check.arg)
    if check.kind == "max_len":
        return len(_as_text(value)) <= int(check.arg)
    raise ValueError(f"unknown check kind {check.kind}")


def describe(check: Check) -> str:
    where = check.path or "reply"
    return {"regex": f"{where} matches /{check.arg}/", "equals": f"{where} == {check.arg}",
            "max_len": f"len({where}) <= {check.arg}"}[check.kind]


async def run_task(provider: Provider, model: str, task: Task, key: str | None = None) -> dict:
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task.prompt}]
    t0 = time.monotonic()
    data, error, tokens = None, None, 0
    try:
        if task.schema:
            data, comp = await structured_chat(provider, model, messages, task.schema, key=key,
                                               max_tokens=task.max_tokens)
            text = comp.text
        else:
            comp = await provider.chat(model, messages, key=key, max_tokens=task.max_tokens)
            text = comp.text
        tokens = comp.completion_tokens
    except StructuredOutputError as e:
        text, error = e.text, str(e)
    except ProviderError as e:
        text, error = "", str(e)
    checks = [{"check": describe(c), "passed": run_check(c, text, data)} for c in task.checks]
    return {"task": task.id, "section": task.section, "text": text, "data": data,
            "error": error, "checks": checks, "seconds": round(time.monotonic() - t0, 2),
            "completion_tokens": tokens}


def select_tasks(sections: list[str] | None = None, ids: list[str] | None = None) -> list[Task]:
    return [t for t in TASKS if (not sections or t.section in sections)
            and (not ids or t.id in ids)]


async def run_eval(provider: Provider, model: str, label: str, out_root: str | Path, *,
                   tasks: list[Task] | None = None, key: str | None = None,
                   echo=print) -> Path:
    tasks = tasks if tasks is not None else TASKS
    run_dir = Path(out_root) / f"{time.strftime('%Y%m%d-%H%M%S')}-{label}"
    run_dir.mkdir(parents=True, exist_ok=False)
    results = []
    with open(run_dir / "outputs.jsonl", "w", encoding="utf-8") as f:
        for i, task in enumerate(tasks, 1):
            r = await run_task(provider, model, task, key)
            results.append(r)
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            passed = sum(c["passed"] for c in r["checks"])
            echo(f"[{i}/{len(tasks)}] {task.id}: {passed}/{len(r['checks'])} checks"
                 f"{'  ERROR ' + r['error'] if r['error'] else ''}")
    total = sum(len(r["checks"]) for r in results)
    passed = sum(c["passed"] for r in results for c in r["checks"])
    meta = {"label": label, "model": model, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "tasks": len(results), "checks_passed": passed, "checks_total": total,
            "errors": sum(1 for r in results if r["error"])}
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    echo(f"{label}: {passed}/{total} checks passed, {meta['errors']} error(s) -> {run_dir}")
    return run_dir


def load_run(run_dir: str | Path) -> tuple[dict, dict[str, dict]]:
    run_dir = Path(run_dir)
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    outputs = {}
    for line in (run_dir / "outputs.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            outputs[r["task"]] = r
    return meta, outputs


JUDGE_MD = """# Judge instructions

You are scoring two anonymous models, A and B, on the same tasks. Score blind: do not open any
file outside this folder, and do not guess which model is which.

For each file in `tasks/`:

1. Read the task, the rubric, both outputs and the automatic check results.
2. Score each output from 0 to 10 against the rubric. Correctness matters most; a confident
   wrong answer scores lower than a short correct one. Ignore length and formatting unless
   the task asks for them.
3. Write a one-line reason.

Write the result to `scores.json` in this folder, in the shape of `scores.template.json`:
`{"<task id>": {"A": <0-10>, "B": <0-10>, "note": "<reason>"}, ...}`. Score every task.
"""


def _render_output(r: dict) -> str:
    if r.get("error") and not r.get("text"):
        return f"(no output: {r['error']})"
    body = json.dumps(r["data"], indent=2, ensure_ascii=False) if r.get("data") is not None \
        else r.get("text", "")
    fence = "json" if r.get("data") is not None else ""
    err = f"\n\nNote: {r['error']}" if r.get("error") else ""
    return f"```{fence}\n{body}\n```{err}"


def _render_checks(r: dict) -> str:
    return "\n".join(f"- [{'x' if c['passed'] else ' '}] {c['check']}" for c in r["checks"]) \
        or "- none"


def make_pack(run_a: str | Path, run_b: str | Path, out_root: str | Path | None = None,
              seed: int | None = None) -> Path:
    """Blind A/B pack. The unblinding key sits next to the pack folder, not inside it."""
    meta_a, out_a = load_run(run_a)
    meta_b, out_b = load_run(run_b)
    common = [t for t in TASKS if t.id in out_a and t.id in out_b]
    if not common:
        raise ValueError("the two runs share no tasks")
    root = Path(out_root) if out_root else Path(run_a).parent.parent / "packs"
    pack = root / f"{time.strftime('%Y%m%d-%H%M%S')}-{meta_a['label']}-vs-{meta_b['label']}"
    (pack / "tasks").mkdir(parents=True)
    rng = random.Random(seed)
    key: dict = {"labels": {}, "runs": {"x": meta_a, "y": meta_b}, "checks": {}}
    for task in common:
        sides = [("x", out_a[task.id]), ("y", out_b[task.id])]
        rng.shuffle(sides)
        key["labels"][task.id] = {"A": sides[0][0], "B": sides[1][0]}
        key["checks"][task.id] = {
            "x": [c["passed"] for c in out_a[task.id]["checks"]],
            "y": [c["passed"] for c in out_b[task.id]["checks"]],
        }
        doc = [f"# {task.id} ({task.section})", "", "## Task", "", task.prompt, "",
               "## Rubric", "", task.rubric, ""]
        for name, (_, r) in zip("AB", sides, strict=True):
            doc += [f"## Output {name}", "", _render_output(r), "", f"Automatic checks for {name}:",
                    "", _render_checks(r), ""]
        (pack / "tasks" / f"{task.id}.md").write_text("\n".join(doc), encoding="utf-8")
    (pack / "JUDGE.md").write_text(JUDGE_MD, encoding="utf-8")
    template = {t.id: {"A": None, "B": None, "note": ""} for t in common}
    (pack / "scores.template.json").write_text(json.dumps(template, indent=2), encoding="utf-8")
    pack.with_name(pack.name + ".key.json").write_text(json.dumps(key, indent=2),
                                                       encoding="utf-8")
    return pack


def report(pack: str | Path, scores_path: str | Path | None = None) -> str:
    pack = Path(pack)
    key = json.loads(pack.with_name(pack.name + ".key.json").read_text(encoding="utf-8"))
    scores = json.loads(Path(scores_path or pack / "scores.json").read_text(encoding="utf-8"))
    labels = {s: key["runs"][s]["label"] for s in ("x", "y")}
    by_section: dict[str, dict[str, list[float]]] = {}
    wins = {"x": 0, "y": 0, "tie": 0}
    missing = []
    sections = {t.id: t.section for t in TASKS}
    for task_id, sides in key["labels"].items():
        s = scores.get(task_id) or {}
        if s.get("A") is None or s.get("B") is None:
            missing.append(task_id)
            continue
        got = {sides["A"]: float(s["A"]), sides["B"]: float(s["B"])}
        sec = by_section.setdefault(sections.get(task_id, "other"), {"x": [], "y": []})
        for side in ("x", "y"):
            sec[side].append(got[side])
        wins["tie" if got["x"] == got["y"] else max(got, key=got.get)] += 1

    def mean(v: list[float]) -> str:
        return f"{statistics.mean(v):.1f}" if v else "-"

    def check_rate(side: str) -> str:
        flat = [p for c in key["checks"].values() for p in c[side]]
        return f"{sum(flat)}/{len(flat)}"

    lines = [f"| Section | {labels['x']} | {labels['y']} |", "|---|---|---|"]
    all_x, all_y = [], []
    for sec, v in sorted(by_section.items()):
        lines.append(f"| {sec} | {mean(v['x'])} | {mean(v['y'])} |")
        all_x += v["x"]
        all_y += v["y"]
    lines.append(f"| **overall (0-10)** | **{mean(all_x)}** | **{mean(all_y)}** |")
    lines.append(f"| task wins | {wins['x']} | {wins['y']} |")
    lines.append(f"| automatic checks | {check_rate('x')} | {check_rate('y')} |")
    out = "\n".join(lines)
    if all_x and all_y:
        mx, my = statistics.mean(all_x), statistics.mean(all_y)
        winner = labels["x"] if mx > my else labels["y"] if my > mx else "tie"
        out += f"\n\nHigher overall score: {winner} ({wins['tie']} tied task(s))."
    if missing:
        out += f"\n\nNot scored: {', '.join(missing)}."
    return out
