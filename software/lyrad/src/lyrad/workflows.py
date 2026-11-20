"""24/7 background workflows: the repo watcher and the notes digest. Both run at the lowest
priority and store their results on Lyra."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from .config import NotesDigestCfg, RepoWatcherCfg
from .prompts import DIGEST_SCHEMA, REVIEW_SCHEMA, digest_messages, review_messages

if TYPE_CHECKING:
    from .tools import Lyra

log = logging.getLogger("lyrad.workflows")
GITHUB_API = "https://api.github.com"


async def _every(minutes: float, fn, name: str) -> None:
    while True:
        try:
            await fn()
        except Exception:  # noqa: BLE001 - a bad poll must not stop the loop
            log.exception("%s failed", name)
        await asyncio.sleep(minutes * 60)


class RepoWatcher:
    """Reviews new commits on each repo's default branch and new heads of open PRs.
    The first poll of a repo only reviews its latest commit, so turning it on is not a flood."""

    def __init__(self, lyra: Lyra, cfg: RepoWatcherCfg, token: str | None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.lyra = lyra
        self.cfg = cfg
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "lyrad"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.http = httpx.AsyncClient(base_url=GITHUB_API, headers=headers, timeout=30,
                                      transport=transport)

    async def _json(self, path: str, **params):
        r = await self.http.get(path, params=params)
        r.raise_for_status()
        return r.json()

    async def _diff(self, path: str) -> str:
        r = await self.http.get(path, headers={"Accept": "application/vnd.github.diff"})
        r.raise_for_status()
        return r.text

    async def _review(self, repo: str, kind: str, ref: str, sha: str, title: str,
                      diff: str) -> None:
        if len(diff) > self.cfg.max_diff_chars:
            diff = diff[: self.cfg.max_diff_chars] + "\n[diff truncated]"
        data, _ = await self.lyra.structured(
            self.lyra.background, "main", review_messages(diff, f"Repo {repo}, {kind} {ref}: "
                                                                f"{title}"), REVIEW_SCHEMA)
        self.lyra.store.add_review(repo, kind, ref, sha, title, data["summary"],
                                   data["findings"])

    async def poll_once(self) -> int:
        budget = self.cfg.max_reviews_per_poll
        done = 0
        for repo in self.cfg.repos:
            info = await self._json(f"/repos/{repo}")
            branch = info["default_branch"]
            commits = await self._json(f"/repos/{repo}/commits", sha=branch, per_page=20)
            key = f"watch:{repo}:{branch}"
            last = self.lyra.store.kv_get(key)
            new = []
            for c in commits:
                if c["sha"] == last:
                    break
                new.append(c)
            if last is None:
                new = new[:1]
            for c in reversed(new):
                if done >= budget:
                    return done
                title = c["commit"]["message"].splitlines()[0][:200]
                if not self.lyra.store.has_review(repo, "commit", branch, c["sha"]):
                    diff = await self._diff(f"/repos/{repo}/commits/{c['sha']}")
                    await self._review(repo, "commit", branch, c["sha"], title, diff)
                    done += 1
                self.lyra.store.kv_set(key, c["sha"])
            for pr in await self._json(f"/repos/{repo}/pulls", state="open", per_page=20):
                if done >= budget:
                    return done
                sha, num = pr["head"]["sha"], str(pr["number"])
                if self.lyra.store.has_review(repo, "pr", num, sha):
                    continue
                diff = await self._diff(f"/repos/{repo}/pulls/{num}")
                await self._review(repo, "pr", num, sha, f"#{num} {pr['title']}", diff)
                done += 1
        return done

    async def run(self) -> None:
        await _every(self.cfg.interval_minutes, self.poll_once, "repo watcher")


class NotesDigest:
    """Summarizes changed notes on the bulk model and indexes them for `search`."""

    def __init__(self, lyra: Lyra, cfg: NotesDigestCfg):
        self.lyra = lyra
        self.cfg = cfg

    def _files(self) -> list[Path]:
        root = Path(self.cfg.path)
        if not root.is_dir():
            return []
        return sorted(p for p in root.rglob("*") if p.is_file()
                      and p.suffix.lower() in self.cfg.extensions
                      and not any(part.startswith(".") for part in p.relative_to(root).parts))

    async def scan_once(self) -> int:
        root = Path(self.cfg.path)
        store = self.lyra.store
        seen, changed = set(), 0
        for p in self._files():
            rel = p.relative_to(root).as_posix()
            seen.add(rel)
            text = p.read_text(encoding="utf-8", errors="replace")
            digest = hashlib.sha256(text.encode()).hexdigest()
            if store.note_hash(rel) == digest:
                continue
            data, _ = await self.lyra.structured(
                self.lyra.background, "bulk", digest_messages(rel, text[: self.cfg.max_file_chars]),
                DIGEST_SCHEMA)
            header = f"{rel}\n{data['summary']}\nKey terms: {', '.join(data['key_terms'])}"
            await self.lyra.index("notes", rel, text, header, self.lyra.background)
            store.put_note(rel, digest, data["summary"], data["key_terms"])
            changed += 1
        for rel in set(store.note_paths()) - seen:
            store.delete_note(rel)
        return changed

    async def run(self) -> None:
        await _every(self.cfg.interval_minutes, self.scan_once, "notes digest")
