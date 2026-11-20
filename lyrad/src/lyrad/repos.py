"""Repo handles: Lyra clones a git ref itself so Claude never pastes large files."""

from __future__ import annotations

import asyncio
import base64
import fnmatch
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

GITHUB_URL = re.compile(r"^https://github\.com/[\w.-]+/[\w.-]+?(\.git)?/?$")
SHA = re.compile(r"^[0-9a-f]{7,40}$")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next"}
MAX_FILE_BYTES = 1_000_000


class RepoError(ValueError):
    pass


class RepoManager:
    def __init__(self, root: str | Path, token: str | None = None, allow_local: bool = False,
                 git: str = "git", reuse_seconds: int = 600):
        self.root = Path(root)
        self.token = token
        self.allow_local = allow_local  # tests only: lets file paths through
        self.git = git
        self.reuse_seconds = reuse_seconds

    def _env(self, use_token: bool) -> dict:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        if use_token and self.token:
            # Passed through the environment so the token never shows in process args or
            # .git/config.
            basic = base64.b64encode(f"x-access-token:{self.token}".encode()).decode()
            env.update({"GIT_CONFIG_COUNT": "1",
                        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraHeader",
                        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}"})
        return env

    async def _git(self, *args: str, cwd: Path | None = None, use_token: bool = False) -> str:
        proc = await asyncio.create_subprocess_exec(
            self.git, *args, cwd=cwd, env=self._env(use_token),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), timeout=300)
        if proc.returncode:
            msg = err.decode(errors="replace").strip().splitlines()
            raise RepoError(f"git {args[0]} failed: {msg[-1] if msg else proc.returncode}")
        return out.decode(errors="replace").strip()

    def _check_url(self, url: str) -> None:
        if GITHUB_URL.match(url):
            return
        if self.allow_local and Path(url).exists():
            return
        raise RepoError("only https://github.com/<owner>/<repo> URLs are allowed")

    async def clone(self, url: str, ref: str | None, owner: str, use_token: bool) -> dict:
        self._check_url(url)
        handle = hashlib.sha1(f"{owner}\0{url}\0{ref}".encode()).hexdigest()[:12]
        d = self.root / handle
        meta_file = d / ".lyra-meta.json"
        if meta_file.exists():
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            if time.time() - meta["created"] < self.reuse_seconds:
                return meta
            shutil.rmtree(d, ignore_errors=True)
        tmp = self.root / f".{handle}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            if ref and SHA.match(ref):
                await self._git("init", "-q", str(tmp))
                await self._git("remote", "add", "origin", url, cwd=tmp)
                await self._git("fetch", "-q", "--depth", "1", "origin", ref, cwd=tmp,
                                use_token=use_token)
                await self._git("checkout", "-q", "FETCH_HEAD", cwd=tmp)
            else:
                args = ["clone", "-q", "--depth", "1"] + (["--branch", ref] if ref else [])
                await self._git(*args, url, str(tmp), use_token=use_token)
            sha = await self._git("rev-parse", "HEAD", cwd=tmp)
            shutil.rmtree(d, ignore_errors=True)
            tmp.rename(d)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        meta = {"handle": handle, "owner": owner, "url": url, "ref": ref, "sha": sha,
                "created": time.time()}
        meta_file.write_text(json.dumps(meta), encoding="utf-8")
        return meta

    def path(self, handle: str, owner: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", handle or ""):
            raise RepoError("bad repo handle")
        d = self.root / handle
        meta_file = d / ".lyra-meta.json"
        if not meta_file.exists():
            raise RepoError(f"unknown repo handle {handle} (handles expire; call repo again)")
        if json.loads(meta_file.read_text(encoding="utf-8"))["owner"] != owner:
            raise RepoError(f"unknown repo handle {handle}")
        return d

    def files(self, handle: str, owner: str) -> list[str]:
        base = self.path(handle, owner)
        out = []
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(x for x in dirnames if x not in SKIP_DIRS)
            for f in sorted(filenames):
                p = Path(dirpath) / f
                if f == ".lyra-meta.json" or p.is_symlink():
                    continue
                if p.stat().st_size <= MAX_FILE_BYTES:
                    out.append(p.relative_to(base).as_posix())
        return out

    def read(self, handle: str, owner: str, patterns: list[str], max_chars: int
             ) -> list[tuple[str, str]]:
        """Text of files matching the glob patterns, until max_chars is reached."""
        base = self.path(handle, owner).resolve()
        picked, total = [], 0
        for rel in self.files(handle, owner):
            if not any(fnmatch.fnmatch(rel, pat) for pat in patterns):
                continue
            p = (base / rel).resolve()
            if not p.is_relative_to(base):
                continue
            raw = p.read_bytes()
            if b"\0" in raw[:4096]:
                continue  # binary
            text = raw.decode("utf-8", errors="replace")
            if total + len(text) > max_chars:
                text = text[: max(0, max_chars - total)] + "\n[truncated]"
            picked.append((rel, text))
            total += len(text)
            if total >= max_chars:
                break
        return picked

    def purge(self, older_than: float) -> int:
        n = 0
        if not self.root.is_dir():
            return 0
        for d in self.root.iterdir():
            meta = d / ".lyra-meta.json"
            if meta.exists() and json.loads(meta.read_text(encoding="utf-8"))["created"] < \
                    older_than:
                shutil.rmtree(d, ignore_errors=True)
                n += 1
        return n
