import json

import jsonschema
import pytest

from lyrad.cli import main
from lyrad.evals.runner import load_run, make_pack, report, run_check, run_eval
from lyrad.evals.tasks import (
    SALES_BEST,
    SALES_TOTAL,
    SECTIONS,
    TASKS,
    changelog,
    incident_log,
    meeting_transcript,
)
from lyrad.providers import MockProvider

pytestmark = pytest.mark.anyio


def F(file, issue, sev="high", line=None):
    return {"file": file, "line": line, "severity": sev, "issue": issue, "fix": "see issue"}


# A correct answer for every task. Each must pass all of its task's checks.
GOLD = {
    "code-py-pagination": {"findings": [
        F("m.py", "start should be (page - 1) * per_page; page 1 skips the first page"),
        F("m.py", "mutable default argument seen=[] is shared between calls", "medium"),
        F("m.py", "total_pages rounds down; use ceil so a partial last page counts", "medium")]},
    "code-ts-async": {"findings": [
        F("s.ts", "forEach does not await async callbacks, so it returns 0; use for...of"),
        F("s.ts", "db.save is not awaited", "medium")]},
    "code-c-memory": {"findings": [
        F("u.c", "strncpy leaves name without a NUL terminator for long input"),
        F("u.c", "i <= len reads one past the end of s")]},
    "code-repo-qa": {"writer": "put_cached (called by search)",
                     "key_format": "q:{user_id}:{sha1(query)[:12]}", "ttl_seconds": 300,
                     "explanation": "search passes ttl=300, overriding 900"},
    "draft-pytest": ("import pytest\nfrom m import parse_duration\n\n"
                     "def test_hm():\n    assert parse_duration('1h30m') == 5400\n\n"
                     "def test_bad():\n    with pytest.raises(ValueError):\n"
                     "        parse_duration('abc')\n"),
    "draft-readme": ("## Usage\n`shrink photos/ --out small/ --width 1280 --quality 85`\n"
                     "Use `--dry-run` to preview."),
    "draft-commit": {"subject": "Add retries with backoff to fetch_json",
                     "body": "Retry 429 and 5xx with exponential backoff and jitter."},
    "sum-incident-log": {"root_cause": "Postgres disk full (No space left on device)",
                         "first_error_time": "14:37:12", "recovered_time": "14:52:03",
                         "affected": "API writes returned 500"},
    "sum-meeting": {"decisions": ["Launch moves to December 4", "Drop the Android widget",
                                  "Use Postgres"],
                    "action_items": [{"owner": "Dana", "task": "Run the load test by Friday"},
                                     {"owner": "Leo", "task": "Update the pricing page"}]},
    "sum-breaking-changes": {"breaking": [
        {"change": "connect() needs timeout", "migration": "pass timeout"},
        {"change": "--legacy-auth removed", "migration": "drop the flag"},
        {"change": "retries renamed", "migration": "rename to max_retries"}]},
    "data-small-table": {"region": SALES_BEST, "total": SALES_TOTAL, "working": "..."},
    "data-pandas-big": ("for c in pd.read_csv('events.csv', chunksize=10**6, "
                        "usecols=['user_id','ts','event','amount']):\n"
                        "    s = s.add(c.groupby('user_id').amount.sum(), fill_value=0)\n"
                        "s.nlargest(10)"),
    "data-sql": ("SELECT c.country, COUNT(DISTINCT c.id), AVG(o.total) FROM orders o JOIN "
                 "customers c ON c.id = o.customer_id WHERE o.created_at >= '2025-01-01' "
                 "GROUP BY c.country ORDER BY 2 DESC LIMIT 5"),
    "ml-gradient": {"dL_dw": "(p - y) * x", "dL_db": "p - y", "steps": "chain rule"},
    "ml-train-loop": {"findings": [
        F("t.py", "missing optimizer.zero_grad()"),
        F("t.py", "total += loss keeps the graph; use loss.item()", "medium"),
        F("t.py", "validation needs torch.no_grad()", "medium"),
        F("t.py", "call model.eval() before validation", "medium")]},
    "math-dice": {"answer": "2/11", "reasoning": "11 outcomes, 2 favorable"},
    "math-inversions": {"count": 8, "method": "merge sort counting"},
    "wf-review": {"summary": "Adds user search", "findings": [
        F("api/users.py", "SQL injection: name is put into the query with an f-string", "high",
          25)]},
    "wf-notes-digest": {"summary": "Dijkstra needs non-negative weights; negative edges break "
                                   "it, use Bellman-Ford.",
                        "key_terms": ["Dijkstra", "priority queue", "Bellman-Ford"]},
}


def test_task_set_shape():
    ids = [t.id for t in TASKS]
    assert len(ids) == len(set(ids)) == len(GOLD) == 19
    assert {t.section for t in TASKS} == set(SECTIONS)
    for t in TASKS:
        assert t.checks and t.rubric
        if t.schema:
            jsonschema.Draft202012Validator.check_schema(t.schema)


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_gold_answers_pass(task):
    gold = GOLD[task.id]
    if task.schema:
        jsonschema.validate(gold, task.schema)
        text, data = json.dumps(gold), gold
    else:
        text, data = gold, None
    failed = [c for c in task.checks if not run_check(c, text, data)]
    assert not failed


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_empty_answers_fail(task):
    assert not all(run_check(c, "", None) for c in task.checks)


def test_generated_inputs_are_stable_and_sized():
    log = incident_log()
    assert log == incident_log() and "14:37:12" in log and "14:52:03" in log
    assert 20_000 < len(log) < 40_000  # about 10K tokens, fits a 16K bulk slot
    t = meeting_transcript()
    assert "December 4" in t and "pricing page" in t
    assert changelog().count("\n") == 39


async def test_mock_run_pack_report(tmp_path):
    runs = tmp_path / "runs"
    a = await run_eval(MockProvider(), "lyra-main", "gemma", runs, echo=lambda *_: None)
    b = await run_eval(MockProvider(), "lyra-main", "gptoss", runs, echo=lambda *_: None)
    meta, outputs = load_run(a)
    assert meta["tasks"] == 19 and len(outputs) == 19
    pack = make_pack(a, b, tmp_path / "packs", seed=1)
    assert (pack / "JUDGE.md").exists() and len(list((pack / "tasks").glob("*.md"))) == 19
    text = (pack / "tasks" / "math-dice.md").read_text(encoding="utf-8")
    assert "gemma" not in text and "gptoss" not in text  # blind
    key = json.loads(pack.with_name(pack.name + ".key.json").read_text(encoding="utf-8"))
    # Score whichever side is gemma 8 and the other 5.
    scores = {tid: {s: 8 if key["runs"][side]["label"] == "gemma" else 5
                    for s, side in sides.items()}
              for tid, sides in key["labels"].items()}
    del scores["math-dice"]
    (pack / "scores.json").write_text(json.dumps(scores), encoding="utf-8")
    out = report(pack)
    assert "| **overall (0-10)** | **8.0** | **5.0** |" in out
    assert "Higher overall score: gemma" in out and "Not scored: math-dice" in out


def test_cli_eval_mock(tmp_path, capsys):
    from conftest import EXAMPLE

    assert main(["--config", str(EXAMPLE), "eval", "run", "--model", "m", "--label", "x",
                 "--mock", "--section", "ml_math", "--out", str(tmp_path)]) == 0
    assert "x: " in capsys.readouterr().out
    assert main(["--config", str(EXAMPLE), "eval", "run", "--model", "m", "--label", "y",
                 "--mock", "--task", "nope", "--out", str(tmp_path)]) == 1
