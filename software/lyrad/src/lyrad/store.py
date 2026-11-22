"""SQLite state: jobs, repo watcher reviews, notes digests, search chunks, small key-values."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time
import uuid
from array import array
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, cls TEXT NOT NULL, kind TEXT NOT NULL,
    payload TEXT NOT NULL, state TEXT NOT NULL, progress REAL DEFAULT 0, message TEXT,
    result TEXT, error TEXT, created REAL NOT NULL, started REAL, finished REAL
);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state, created);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY, repo TEXT NOT NULL, ref_kind TEXT NOT NULL, ref TEXT NOT NULL,
    sha TEXT NOT NULL, title TEXT, created REAL NOT NULL, summary TEXT, findings TEXT,
    UNIQUE(repo, ref_kind, ref, sha)
);
CREATE TABLE IF NOT EXISTS notes (
    path TEXT PRIMARY KEY, hash TEXT NOT NULL, summary TEXT, key_terms TEXT, updated REAL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY, corpus TEXT NOT NULL, source TEXT NOT NULL, start INTEGER,
    text TEXT NOT NULL, vec BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_corpus ON chunks(corpus, source);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS job_keys (job_id TEXT PRIMARY KEY, key TEXT NOT NULL);
"""

TERMINAL = ("done", "failed", "cancelled")


def _vec_blob(v: list[float]) -> bytes:
    return array("f", v).tobytes()


def _blob_vec(b: bytes) -> list[float]:
    a = array("f")
    a.frombytes(b)
    return a.tolist()


class Store:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            # Owner-only: the database holds callers' keys while their jobs wait or run.
            Path(path).touch(mode=0o600, exist_ok=True)
            with contextlib.suppress(OSError):
                os.chmod(path, 0o600)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)

    def _q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # jobs

    def add_job(self, owner: str, cls: str, kind: str, payload: dict) -> str:
        job_id = uuid.uuid4().hex[:12]
        self._q("INSERT INTO jobs (id, owner, cls, kind, payload, state, created) "
                "VALUES (?, ?, ?, ?, ?, 'queued', ?)",
                (job_id, owner, cls, kind, json.dumps(payload), time.time()))
        return job_id

    def get_job(self, job_id: str) -> dict | None:
        rows = self._q("SELECT * FROM jobs WHERE id = ?", (job_id,))
        return self._job(rows[0]) if rows else None

    @staticmethod
    def _job(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        d["result"] = json.loads(d["result"]) if d["result"] else None
        return d

    def update_job(self, job_id: str, **fields: Any) -> None:
        if "result" in fields:
            fields["result"] = json.dumps(fields["result"])
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._q(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))
        if fields.get("state") in TERMINAL:
            self._q("DELETE FROM job_keys WHERE job_id = ?", (job_id,))

    # A caller's LiteLLM key is kept only while their job is queued or running, so a job
    # requeued after a restart still runs (and is billed) under the caller's own key. The
    # lyra user can already read the LiteLLM master key in lyra.env, so this adds no exposure.

    def set_job_key(self, job_id: str, key: str) -> None:
        self._q("INSERT OR REPLACE INTO job_keys (job_id, key) VALUES (?, ?)", (job_id, key))

    def job_key(self, job_id: str) -> str | None:
        rows = self._q("SELECT key FROM job_keys WHERE job_id = ?", (job_id,))
        return rows[0]["key"] if rows else None

    def queued_jobs(self, ranks: dict[str, int]) -> list[dict]:
        rows = self._q("SELECT * FROM jobs WHERE state = 'queued' ORDER BY created")
        jobs = [self._job(r) for r in rows]
        return sorted(jobs, key=lambda j: (ranks.get(j["cls"], 99), j["created"]))

    def count_jobs(self, state: str) -> int:
        return self._q("SELECT COUNT(*) AS n FROM jobs WHERE state = ?", (state,))[0]["n"]

    def requeue_running(self) -> int:
        with self._lock:
            cur = self._db.execute("UPDATE jobs SET state = 'queued', started = NULL "
                                   "WHERE state = 'running'")
            return cur.rowcount

    def purge_jobs(self, older_than: float) -> int:
        with self._lock:
            cur = self._db.execute(
                "DELETE FROM jobs WHERE state IN ('done', 'failed', 'cancelled') AND finished < ?",
                (older_than,))
            self._db.execute("DELETE FROM job_keys WHERE job_id NOT IN "
                             "(SELECT id FROM jobs WHERE state IN ('queued', 'running'))")
            return cur.rowcount

    # reviews

    def has_review(self, repo: str, ref_kind: str, ref: str, sha: str) -> bool:
        return bool(self._q("SELECT 1 FROM reviews WHERE repo=? AND ref_kind=? AND ref=? AND sha=?",
                            (repo, ref_kind, ref, sha)))

    def add_review(self, repo: str, ref_kind: str, ref: str, sha: str, title: str,
                   summary: str, findings: list) -> None:
        self._q("INSERT OR REPLACE INTO reviews (repo, ref_kind, ref, sha, title, created, "
                "summary, findings) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (repo, ref_kind, ref, sha, title, time.time(), summary, json.dumps(findings)))

    def list_reviews(self, repo: str | None = None, limit: int = 10) -> list[dict]:
        if repo:
            rows = self._q("SELECT * FROM reviews WHERE repo = ? ORDER BY created DESC, id DESC "
                           "LIMIT ?", (repo, limit))
        else:
            rows = self._q("SELECT * FROM reviews ORDER BY created DESC, id DESC LIMIT ?",
                           (limit,))
        out = []
        for r in rows:
            d = dict(r)
            d["findings"] = json.loads(d["findings"] or "[]")
            out.append(d)
        return out

    # notes

    def note_hash(self, path: str) -> str | None:
        rows = self._q("SELECT hash FROM notes WHERE path = ?", (path,))
        return rows[0]["hash"] if rows else None

    def put_note(self, path: str, digest: str, summary: str, key_terms: list[str]) -> None:
        self._q("INSERT OR REPLACE INTO notes (path, hash, summary, key_terms, updated) "
                "VALUES (?, ?, ?, ?, ?)", (path, digest, summary, json.dumps(key_terms),
                                           time.time()))

    def note_paths(self) -> list[str]:
        return [r["path"] for r in self._q("SELECT path FROM notes")]

    def delete_note(self, path: str) -> None:
        self._q("DELETE FROM notes WHERE path = ?", (path,))
        self._q("DELETE FROM chunks WHERE corpus = 'notes' AND source = ?", (path,))

    # search chunks

    def replace_chunks(self, corpus: str, source: str,
                       chunks: list[tuple[int, str, list[float]]]) -> None:
        with self._lock:
            self._db.execute("BEGIN")
            self._db.execute("DELETE FROM chunks WHERE corpus = ? AND source = ?",
                             (corpus, source))
            self._db.executemany(
                "INSERT INTO chunks (corpus, source, start, text, vec) VALUES (?, ?, ?, ?, ?)",
                [(corpus, source, s, t, _vec_blob(v)) for s, t, v in chunks])
            self._db.execute("COMMIT")

    def corpus_chunks(self, corpus: str) -> list[dict]:
        rows = self._q("SELECT source, start, text, vec FROM chunks WHERE corpus = ?", (corpus,))
        return [{"source": r["source"], "start": r["start"], "text": r["text"],
                 "vec": _blob_vec(r["vec"])} for r in rows]

    def has_corpus(self, corpus: str) -> bool:
        return bool(self._q("SELECT 1 FROM chunks WHERE corpus = ? LIMIT 1", (corpus,)))

    def corpora(self, prefix: str = "") -> list[str]:
        rows = self._q("SELECT DISTINCT corpus FROM chunks WHERE corpus LIKE ?", (prefix + "%",))
        return [r["corpus"] for r in rows]

    def delete_corpus(self, corpus: str) -> None:
        self._q("DELETE FROM chunks WHERE corpus = ?", (corpus,))

    # key-value

    def kv_get(self, key: str, default: Any = None) -> Any:
        rows = self._q("SELECT value FROM kv WHERE key = ?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def kv_set(self, key: str, value: Any) -> None:
        self._q("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", (key, json.dumps(value)))

    def kv_delete(self, key: str) -> None:
        self._q("DELETE FROM kv WHERE key = ?", (key,))

    def kv_keys(self, prefix: str) -> list[str]:
        rows = self._q("SELECT key FROM kv WHERE substr(key, 1, ?) = ?", (len(prefix), prefix))
        return [r["key"] for r in rows]
