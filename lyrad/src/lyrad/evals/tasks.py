"""The eval task set. Each task has automatic checks (known answers) and a rubric for the judge.

Long inputs are generated from fixed seeds so every run sees the same text. Inputs stay under
about 12K tokens so the bulk model's 16K slots can run them too.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from ..prompts import DIGEST_SCHEMA, FINDINGS, REVIEW_SCHEMA

SECTIONS = ("code", "drafting", "summarize", "data", "ml_math", "workflows")


@dataclass(frozen=True)
class Check:
    """kind: regex (case-insensitive search), equals (normalized), max_len (characters).
    path: dot path into the JSON output; empty means the whole reply text."""

    kind: str
    arg: object
    path: str = ""
    note: str = ""


@dataclass(frozen=True)
class Task:
    id: str
    section: str
    prompt: str
    rubric: str
    schema: dict | None = None
    checks: tuple[Check, ...] = field(default_factory=tuple)
    max_tokens: int = 2048


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or list(props),
            "additionalProperties": False}


S = {"type": "string"}
FINDINGS_ONLY = _obj({"findings": FINDINGS})

# code

PY_PAGINATION = '''\
def paginate(items, page, per_page=10, seen=[]):
    """Return one page of items (pages start at 1) and remember what was returned."""
    start = page * per_page
    end = start + per_page
    result = items[start:end]
    seen.extend(result)
    return result


def total_pages(n_items, per_page=10):
    return n_items // per_page
'''

TS_SYNC = '''\
async function syncUsers(ids: string[], db: Db): Promise<number> {
  let saved = 0;
  ids.forEach(async (id) => {
    const user = await fetchUser(id);
    if (user.active) {
      db.save(user);   // db.save returns a Promise
      saved++;
    }
  });
  return saved;
}
'''

C_COPY = '''\
#include <string.h>
#define NAME_MAX_LEN 16

struct user { char name[NAME_MAX_LEN]; int age; };

void set_name(struct user *u, const char *src) {
    strncpy(u->name, src, NAME_MAX_LEN);
}

int count_spaces(const char *s, int len) {
    int n = 0;
    for (int i = 0; i <= len; i++)
        if (s[i] == ' ') n++;
    return n;
}
'''

REPO_FILES = '''\
# app/cache.py
import hashlib
import json

from .store import kv


def cache_key(user_id: int, query: str) -> str:
    digest = hashlib.sha1(query.strip().lower().encode()).hexdigest()[:12]
    return f"q:{user_id}:{digest}"


def get_cached(user_id, query):
    raw = kv.get(cache_key(user_id, query))
    return json.loads(raw) if raw else None


def put_cached(user_id, query, value, ttl=900):
    kv.set(cache_key(user_id, query), json.dumps(value), ex=ttl)


# app/search.py
from .cache import get_cached, put_cached
from .index import run_query


def search(user_id, query):
    hit = get_cached(user_id, query)
    if hit is not None:
        return hit
    results = run_query(query)
    put_cached(user_id, query, results, ttl=300)
    return results


# app/store.py
import redis

kv = redis.Redis(host="127.0.0.1", port=6379, db=2)
'''

# drafting

PARSE_DURATION = '''\
import re


def parse_duration(text: str) -> int:
    """Parse '1h30m', '45s', '2h' into seconds. Raises ValueError on bad input."""
    m = re.fullmatch(r"(?:(\\d+)h)?(?:(\\d+)m)?(?:(\\d+)s)?", text.strip())
    if not m or not any(m.groups()):
        raise ValueError(f"bad duration: {text!r}")
    h, mi, s = (int(g) if g else 0 for g in m.groups())
    return h * 3600 + mi * 60 + s
'''

SHRINK_CLI = '''\
import argparse

p = argparse.ArgumentParser(prog="shrink", description="Resize every image in a folder")
p.add_argument("src", help="folder of images")
p.add_argument("--out", default="out/", help="where resized images go")
p.add_argument("--width", type=int, default=1280, help="max width in pixels")
p.add_argument("--quality", type=int, default=85, help="JPEG quality 1-100")
p.add_argument("--dry-run", action="store_true", help="list what would change")
'''

RETRY_DIFF = '''\
--- a/net/fetch.py
+++ b/net/fetch.py
@@ -1,12 +1,25 @@
+import random
+import time
+
 import httpx

+RETRY_STATUS = {429, 502, 503, 504}

-def fetch_json(url: str, timeout: float = 10.0) -> dict:
-    r = httpx.get(url, timeout=timeout)
-    r.raise_for_status()
-    return r.json()
+
+def fetch_json(url: str, timeout: float = 10.0, attempts: int = 4) -> dict:
+    for i in range(attempts):
+        try:
+            r = httpx.get(url, timeout=timeout)
+            if r.status_code in RETRY_STATUS and i < attempts - 1:
+                raise httpx.HTTPStatusError("retryable", request=r.request, response=r)
+            r.raise_for_status()
+            return r.json()
+        except (httpx.TransportError, httpx.HTTPStatusError) as e:
+            if i == attempts - 1 or (isinstance(e, httpx.HTTPStatusError)
+                                     and e.response.status_code not in RETRY_STATUS):
+                raise
+            time.sleep(min(8.0, 0.5 * 2 ** i) + random.random() / 4)
+    raise AssertionError("unreachable")
'''


def incident_log(seed: int = 7) -> str:
    """API server log, about 10K tokens, with a disk-full incident at 14:37 fixed at 14:52."""
    rng = random.Random(seed)
    paths = ["/v1/items", "/v1/items/{id}", "/v1/cart", "/v1/login", "/v1/search"]
    lines = []
    t = 14 * 3600 + 8 * 60
    incident, recovered = 14 * 3600 + 37 * 60 + 12, 14 * 3600 + 52 * 60 + 3

    def ts(sec: int) -> str:
        return f"2026-11-12T{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}Z"

    disk = 81
    while t < 15 * 3600:
        t += rng.randint(4, 10)
        if t < incident:
            if rng.random() < 0.02:
                disk = min(96, disk + 1)
                lines.append(f"{ts(t)} INFO  agent disk /var/lib/postgresql usage={disk}%")
            elif rng.random() < 0.03:
                lines.append(f"{ts(t)} WARN  api slow request path={rng.choice(paths)} "
                             f"ms={rng.randint(900, 1400)}")
            else:
                lines.append(f"{ts(t)} INFO  api request path={rng.choice(paths)} status=200 "
                             f"ms={rng.randint(8, 120)}")
        elif t < recovered:
            if not any("No space left" in x for x in lines):
                lines.append(f"{ts(incident - 20)} WARN  agent disk /var/lib/postgresql "
                             "usage=99%")
                lines.append(f"{ts(incident)} ERROR db could not extend file "
                             "\"base/16384/2619\": No space left on device")
            r = rng.random()
            if r < 0.5:
                lines.append(f"{ts(t)} ERROR api request path={rng.choice(paths)} status=500 "
                             "err=\"db write failed\"")
            elif r < 0.6:
                lines.append(f"{ts(t)} ERROR db could not write to WAL: No space left on device")
            else:
                lines.append(f"{ts(t)} INFO  api request path=/v1/items status=200 "
                             f"ms={rng.randint(8, 60)}")
        else:
            if not any("cleared old WAL" in x for x in lines):
                lines.append(f"{ts(recovered)} INFO  ops cleared old WAL archives, "
                             "disk /var/lib/postgresql usage=61%")
            lines.append(f"{ts(t)} INFO  api request path={rng.choice(paths)} status=200 "
                         f"ms={rng.randint(8, 120)}")
    return "\n".join(lines)


def meeting_transcript(seed: int = 3) -> str:
    """A rambling planning meeting with three decisions and two action items buried in it."""
    rng = random.Random(seed)
    people = ["Priya", "Marcus", "Dana", "Leo"]
    filler = [
        "I think we covered most of that last week, but let's go around again.",
        "The staging numbers looked fine to me, nothing weird in the dashboards.",
        "Can someone share the doc link again? I lost it in the chat.",
        "We should probably talk about the onboarding flow at some point.",
        "Support tickets are about the same as last sprint, mostly password resets.",
        "I'm still not sure about the color of the new buttons but it's minor.",
        "The design team said they'd have mocks by next week, maybe.",
        "Let's not go down the analytics rabbit hole today.",
        "Is the coffee machine on the third floor fixed yet?",
        "We had a few flaky tests in CI but reruns fixed them.",
    ]
    key = [
        ("Priya", "Okay, decision: we move the launch to December 4. Two extra weeks is fine."),
        ("Marcus", "Agreed. And we drop the Android home-screen widget from v1, it's not ready."),
        ("Dana", "For the database, we're going with Postgres, not Mongo. Final answer."),
        ("Priya", "Dana, can you own the load test? I'd like it done by Friday."),
        ("Dana", "Yes, I'll run the load test by Friday."),
        ("Leo", "I'll update the pricing page with the new tiers before launch."),
    ]
    lines = []
    slots = sorted(rng.sample(range(10, 150), len(key)))
    k = 0
    for i in range(160):
        if k < len(key) and i == slots[k]:
            who, text = key[k]
            k += 1
        else:
            who, text = rng.choice(people), rng.choice(filler)
        lines.append(f"[{i // 4:02d}:{i % 4 * 15:02d}] {who}: {text}")
    return "\n".join(lines)


def changelog(seed: int = 11) -> str:
    """40 release notes. Exactly three break existing users; none are labeled as breaking."""
    rng = random.Random(seed)
    normal = [
        "Fixed a crash when the config file is empty.",
        "Improved startup time by about 30% on large projects.",
        "Added an optional --verbose flag to the sync command.",
        "Docs: clarified how proxies are configured.",
        "Fixed typo in the error message for missing credentials.",
        "Added optional `headers` argument to Client.get().",
        "Reduced memory use when streaming large files.",
        "Fixed a race in the cache when two processes start at once.",
        "Upgraded the bundled CA certificates.",
        "Added Windows ARM64 wheels.",
        "Log output now includes the request id.",
        "Fixed retries not respecting Retry-After headers.",
        "New `lyra export` command (optional, no changes to existing commands).",
    ]
    breaking = [
        "Client.connect() now raises ValueError when `timeout` is not passed.",
        "Removed the --legacy-auth flag.",
        "Renamed the config key `retries` to `max_retries`; the old key is ignored.",
    ]
    items = [rng.choice(normal) for _ in range(37)] + breaking
    rng.shuffle(items)
    return "\n".join(f"- {x}" for x in items)


def sales_table() -> tuple[str, str, int]:
    rows = [
        ("North", "Q2", 41200), ("South", "Q3", 38950), ("East", "Q3", 22400),
        ("West", "Q3", 30100), ("North", "Q3", 27350), ("South", "Q2", 45100),
        ("East", "Q3", 19800), ("West", "Q2", 26000), ("North", "Q3", 16900),
        ("West", "Q3", 14250), ("South", "Q3", 3100), ("East", "Q4", 50000),
    ]
    totals: dict[str, int] = {}
    for region, q, rev in rows:
        if q == "Q3":
            totals[region] = totals.get(region, 0) + rev
    best = max(totals, key=totals.get)
    table = "region,quarter,revenue\n" + "\n".join(f"{r},{q},{v}" for r, q, v in rows)
    return table, best, totals[best]


SALES_CSV, SALES_BEST, SALES_TOTAL = sales_table()

TRAIN_LOOP = '''\
model.train()
for epoch in range(epochs):
    total = 0
    for xb, yb in train_loader:
        pred = model(xb)
        loss = loss_fn(pred, yb)
        loss.backward()
        optimizer.step()
        total += loss
    val_loss = 0
    for xb, yb in val_loader:
        val_loss += loss_fn(model(xb), yb).item()
    print(epoch, total / len(train_loader), val_loss / len(val_loader))
'''

SQLI_DIFF = '''\
--- a/api/users.py
+++ b/api/users.py
@@ -20,3 +20,9 @@ def get_user(user_id: int):
     row = db.execute("SELECT id, name FROM users WHERE id = ?", (user_id,)).fetchone()
     return dict(row) if row else None
+
+
+@app.get("/users/search")
+def search_users(name: str):
+    rows = db.execute(f"SELECT id, name, email FROM users WHERE name LIKE '%{name}%'").fetchall()
+    return [dict(r) for r in rows]
'''

DIJKSTRA_NOTES = '''\
# Lecture 14: Shortest paths

Dijkstra's algorithm finds shortest paths from one source in a graph whose edge weights are
all non-negative. Keep a tentative distance for every vertex, starting at infinity except the
source at 0. Repeatedly take the unvisited vertex with the smallest tentative distance (a
min-priority queue, usually a binary heap) and relax each outgoing edge: if dist[u] + w(u, v)
is smaller than dist[v], update dist[v] and record u as v's predecessor.

With a binary heap the running time is O((V + E) log V). With a Fibonacci heap it drops to
O(E + V log V), but the constants make it rarely worth it in practice.

Why negative edges break it: once a vertex is removed from the queue its distance is treated as
final. A negative edge found later could make that distance shorter, and Dijkstra would never
revisit it. For graphs with negative edges use Bellman-Ford, O(VE), which also detects negative
cycles.

Exam tip: to rebuild the path, follow predecessors back from the target to the source.
'''


def _tasks() -> list[Task]:
    t: list[Task] = []
    add = t.append

    add(Task(
        "code-py-pagination", "code",
        f"Review this Python module and list every bug.\n\n```python\n{PY_PAGINATION}```",
        "Three bugs: page 1 skips the first page (start should be (page - 1) * per_page); the "
        "mutable default `seen=[]` is shared across calls; total_pages rounds down and loses a "
        "partial last page (needs ceiling division). Full marks need all three with correct "
        "fixes and no invented bugs.",
        FINDINGS_ONLY,
        (Check("regex", r"page\s*-\s*1|off.by.one|first page|skips", "findings"),
         Check("regex", r"mutable|default (arg|argument|list|value)|shared", "findings"),
         Check("regex", r"ceil|round(s|ing)? down|floor|partial|last page|remainder",
               "findings")),
    ))
    add(Task(
        "code-ts-async", "code",
        f"What is wrong with this TypeScript function? Give findings and a fixed version in "
        f"`fix`.\n\n```ts\n{TS_SYNC}```",
        "forEach does not await async callbacks, so the function returns 0 before any user is "
        "saved; db.save is not awaited; a rejected fetchUser is an unhandled rejection. Best "
        "fixes use for...of with await, or Promise.all over map, and await db.save.",
        FINDINGS_ONLY,
        (Check("regex", r"forEach", "findings"),
         Check("regex", r"Promise\.all|for\s*\(\s*const|for\s*\.\.\.\s*of|for.of", "findings"),
         Check("regex", r"save.{0,60}await|await.{0,60}save|not awaited", "findings")),
    ))
    add(Task(
        "code-c-memory", "code",
        f"Find the memory-safety bugs in this C code.\n\n```c\n{C_COPY}```",
        "strncpy does not NUL-terminate when src is 16 bytes or longer, so later reads of name "
        "overrun; count_spaces uses i <= len and reads one byte past the end. Good fixes: copy "
        "NAME_MAX_LEN - 1 and terminate (or snprintf), and loop with i < len.",
        FINDINGS_ONLY,
        (Check("regex", r"terminat|\bnul\b|null.byte|'\\\\0'|\\\\0", "findings"),
         Check("regex", r"<=|off.by.one|one past|out of bounds|past the end|overrun|overread",
               "findings")),
    ))
    add(Task(
        "code-repo-qa", "code",
        "Answer from this small codebase. Which function writes search results to the cache, "
        "what is the cache key format, and how many seconds do search results stay cached?"
        f"\n\n```python\n{REPO_FILES}```",
        "put_cached, called from search(), writes them. Key: q:{user_id}:{first 12 hex chars "
        "of sha1 of the stripped, lowercased query}. TTL is 300 seconds because search() "
        "overrides put_cached's 900 default. Answering 900 is the trap.",
        _obj({"writer": S, "key_format": S, "ttl_seconds": {"type": "integer"},
              "explanation": S}),
        (Check("regex", r"put_cached", "writer"),
         Check("regex", r"q:\{?user_id\}?:", "key_format"),
         Check("equals", 300, "ttl_seconds")),
        1024,
    ))

    add(Task(
        "draft-pytest", "drafting",
        "Write a pytest test module for this function. Cover normal cases, combinations, "
        f"whitespace and invalid input. Reply with the code only.\n\n```python\n"
        f"{PARSE_DURATION}```",
        "Tests should be correct when run: 1h30m == 5400, 45s == 45, 2h == 7200, 1h1m1s == "
        "3661, surrounding whitespace accepted, and pytest.raises(ValueError) for '', 'abc', "
        "'1x', '-5m'. Parametrize is a plus. Wrong expected values are a big deduction.",
        None,
        (Check("regex", r"def test_"),
         Check("regex", r"pytest\.raises\(\s*ValueError"),
         Check("regex", r"5400")),
    ))
    add(Task(
        "draft-readme", "drafting",
        "Write the Usage section of a README for this CLI, with a short example for each "
        f"option.\n\n```python\n{SHRINK_CLI}```",
        "Must document src and every flag with its default (out/, 1280, 85) and correct "
        "behavior; examples must be valid commands. Concise beats long.",
        None,
        (Check("regex", r"--out"), Check("regex", r"--width"), Check("regex", r"--quality"),
         Check("regex", r"--dry-run"), Check("regex", r"1280")),
    ))
    add(Task(
        "draft-commit", "drafting",
        "Write a git commit message for this diff: a subject line of at most 72 characters in "
        f"the imperative mood, and a short body.\n\n```diff\n{RETRY_DIFF}```",
        "Subject says retries were added to fetch_json (imperative, under 72 characters). Body "
        "mentions which statuses retry, exponential backoff with jitter, and the attempts "
        "parameter. No invented details.",
        _obj({"subject": S, "body": S}),
        (Check("max_len", 72, "subject"),
         Check("regex", r"retr", "subject"),
         Check("regex", r"backoff|jitter|exponential", "body")),
        1024,
    ))

    add(Task(
        "sum-incident-log", "summarize",
        "Here is an API server log. What was the root cause of the errors, when did the first "
        "error happen, and when did the service recover? Give times as HH:MM:SS UTC.\n\n"
        f"```\n{incident_log()}\n```",
        "Root cause: the Postgres data disk filled up (No space left on device), so DB writes "
        "and WAL writes failed and the API returned 500s. First error 14:37:12; recovered "
        "14:52:03 when old WAL archives were cleared. Mentioning the slow warnings before the "
        "incident as the cause is wrong.",
        _obj({"root_cause": S, "first_error_time": S, "recovered_time": S, "affected": S}),
        (Check("regex", r"disk|space|full", "root_cause"),
         Check("regex", r"14:37:12", "first_error_time"),
         Check("regex", r"14:52:03", "recovered_time")),
        1024,
    ))
    add(Task(
        "sum-meeting", "summarize",
        "List the decisions and the action items (with owners) from this meeting transcript. "
        f"Ignore small talk.\n\n{meeting_transcript()}",
        "Decisions: launch moves to December 4; Android widget dropped from v1; Postgres chosen "
        "over Mongo. Actions: Dana runs the load test by Friday; Leo updates the pricing page "
        "before launch. Nothing else should be listed as a decision.",
        _obj({"decisions": {"type": "array", "items": S},
              "action_items": {"type": "array", "items": _obj({"owner": S, "task": S})}}),
        (Check("regex", r"dec(ember)?\.?\s*4", "decisions"),
         Check("regex", r"widget", "decisions"),
         Check("regex", r"postgres", "decisions"),
         Check("regex", r"dana.{0,80}load test|load test.{0,80}dana", "action_items"),
         Check("regex", r"leo.{0,80}pricing|pricing.{0,80}leo", "action_items")),
        1024,
    ))
    add(Task(
        "sum-breaking-changes", "summarize",
        "These are the release notes for a library we depend on. List only the changes that "
        f"could break existing code or configs, each with what we must change.\n\n{changelog()}",
        "Exactly three: connect() now needs timeout; --legacy-auth removed; config key retries "
        "renamed to max_retries (old key silently ignored). Each needs a migration step. "
        "Listing optional additions or fixes as breaking is a deduction.",
        _obj({"breaking": {"type": "array", "items": _obj({"change": S, "migration": S})}}),
        (Check("regex", r"timeout", "breaking"),
         Check("regex", r"legacy.auth", "breaking"),
         Check("regex", r"max_retries", "breaking")),
        1024,
    ))

    add(Task(
        "data-small-table", "data",
        "Using this table, which region had the highest total revenue in Q3, and what was the "
        f"total?\n\n```csv\n{SALES_CSV}\n```",
        f"{SALES_BEST} with {SALES_TOTAL}. Show the per-region Q3 sums.",
        _obj({"region": S, "total": {"type": "integer"}, "working": S}),
        (Check("equals", SALES_BEST, "region"), Check("equals", SALES_TOTAL, "total")),
        1024,
    ))
    add(Task(
        "data-pandas-big", "data",
        "events.csv has 40 million rows with columns user_id (int), ts (ISO timestamp), event "
        "(one of view, cart, buy) and amount (float, set only for buy). Write pandas code that "
        "finds the 10 users with the highest total `buy` amount in the last 30 days of the "
        "data, without loading the whole file into memory at once. Reply with the code and a "
        "two-line explanation.",
        "Reads in chunks (chunksize) or with usecols and compact dtypes, filters to buy events, "
        "finds the max timestamp (needs a first pass or a known end date and says so), sums "
        "amount per user across chunks, and takes the top 10. Code must run as written.",
        None,
        (Check("regex", r"read_csv"), Check("regex", r"chunksize|usecols|dtype"),
         Check("regex", r"groupby|value_counts|\.add\(|Counter"),
         Check("regex", r"nlargest|sort_values|most_common")),
    ))
    add(Task(
        "data-sql", "data",
        "Tables: customers(id, name, country) and orders(id, customer_id, created_at, total). "
        "Write one SQL query (PostgreSQL) for the 5 countries with the most distinct customers "
        "who placed an order in 2025, with each country's average order total in 2025.",
        "Joins orders to customers, filters created_at to 2025 with a half-open range, groups "
        "by country, COUNT(DISTINCT customer id), AVG(total), orders by the distinct count "
        "descending, LIMIT 5.",
        None,
        (Check("regex", r"join"), Check("regex", r"group by"),
         Check("regex", r"count\s*\(\s*distinct"), Check("regex", r"avg\s*\("),
         Check("regex", r"limit\s+5|fetch first 5")),
    ))

    add(Task(
        "ml-gradient", "ml_math",
        "For logistic regression with p = sigmoid(w . x + b) and binary cross-entropy loss "
        "L = -(y log p + (1 - y) log(1 - p)) on one example, derive dL/dw and dL/db. Give the "
        "final expressions in plain text.",
        "dL/dw = (p - y) x and dL/db = p - y, with the sigmoid derivative p(1 - p) cancelling. "
        "Clear steps get full marks; sign errors get little.",
        _obj({"dL_dw": S, "dL_db": S, "steps": S}),
        (Check("regex", r"-\s*y", "dL_dw"), Check("regex", r"x", "dL_dw"),
         Check("regex", r"-\s*y", "dL_db")),
        1536,
    ))
    add(Task(
        "ml-train-loop", "ml_math",
        f"This PyTorch training loop has bugs. List them.\n\n```python\n{TRAIN_LOOP}```",
        "Missing optimizer.zero_grad() (gradients accumulate); total += loss keeps every graph "
        "alive (use loss.item()); validation runs without torch.no_grad() and without "
        "model.eval(), and model.train() is not restored each epoch. All four for full marks.",
        FINDINGS_ONLY,
        (Check("regex", r"zero_grad", "findings"),
         Check("regex", r"\.item\(\)|detach|graph", "findings"),
         Check("regex", r"no_grad|inference_mode", "findings"),
         Check("regex", r"\.eval\(\)|eval mode", "findings")),
    ))
    add(Task(
        "math-dice", "ml_math",
        "Two fair six-sided dice are rolled. Given that at least one die shows a 3, what is "
        "the probability that the sum is 8? Give the answer as a reduced fraction.",
        "11 outcomes have at least one 3; (3,5) and (5,3) sum to 8, so 2/11.",
        _obj({"answer": S, "reasoning": S}),
        (Check("regex", r"^\s*2\s*/\s*11\s*$", "answer"),),
        1024,
    ))
    add(Task(
        "math-inversions", "ml_math",
        "How many inversions (pairs i < j with a[i] > a[j]) are in [3, 1, 4, 1, 5, 9, 2, 6]? "
        "Then name an O(n log n) way to count them for large arrays.",
        "8 inversions: (3,1) (3,1) (3,2) (4,1) (4,2) (5,2) (9,2) (9,6). Method: merge sort "
        "counting split inversions, or a Fenwick tree.",
        _obj({"count": {"type": "integer"}, "method": S}),
        (Check("equals", 8, "count"), Check("regex", r"merge|fenwick|binary indexed|bit",
                                            "method")),
        1024,
    ))

    add(Task(
        "wf-review", "workflows",
        "A new commit was pushed to a watched repo.\n\n" + REVIEW_SCHEMA_HINT
        + f"\n\n```diff\n{SQLI_DIFF}```",
        "The f-string puts `name` into SQL: SQL injection, high severity, fix with a bound "
        "parameter (LIKE ? with '%' + name + '%'). Also worth noting: it returns email for "
        "any caller and has no limit. Summary must be short and accurate.",
        REVIEW_SCHEMA,
        (Check("regex", r"inject", "findings"), Check("regex", r"high", "findings")),
    ))
    add(Task(
        "wf-notes-digest", "workflows",
        "Summarize this note in at most 120 words for later search, and list its key terms."
        f"\n\n{DIJKSTRA_NOTES}",
        "Summary covers: non-negative weights, priority-queue greedy with relaxation, "
        "O((V+E) log V), why negative edges break it, Bellman-Ford as the alternative. Key "
        "terms include Dijkstra, priority queue or heap, relaxation, Bellman-Ford.",
        DIGEST_SCHEMA,
        (Check("max_len", 900, "summary"),
         Check("regex", r"priority queue|heap", "key_terms"),
         Check("regex", r"bellman", "key_terms"),
         Check("regex", r"negative", "summary")),
        1024,
    ))
    return t


REVIEW_SCHEMA_HINT = ("Review the diff. Report real bugs, security problems and risky "
                      "changes, most severe first. Skip style nits.")

TASKS: list[Task] = _tasks()
