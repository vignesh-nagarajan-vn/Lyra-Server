"""The `run` sandbox: a throwaway Docker container per run.

Lyra uses rootless Docker, so root inside the container maps to the unprivileged `lyra` user
on the host. On top of that: no network, no capabilities, no new privileges, read-only root,
CPU, memory, process and time limits. --memory-swap equals --memory, so a run never
swaps: it is killed at its limit instead. Only the run's own folder is writable.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

from .config import SandboxCfg

INLINE_FILE_BYTES = 8_000


@dataclass
class RunResult:
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    seconds: float
    files: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


class Runner(Protocol):
    async def run(self, work: Path, argv: list[str], *, repo: Path | None, timeout: int
                  ) -> tuple[int | None, bytes, bytes, bool]: ...


async def _exec(argv: list[str], timeout: int, cwd: Path | None = None,
                on_timeout=None) -> tuple[int | None, bytes, bytes, bool]:
    proc = await asyncio.create_subprocess_exec(*argv, cwd=cwd, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return proc.returncode, out, err, False
    except TimeoutError:
        if on_timeout:
            await on_timeout()
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        out, err = await proc.communicate()
        return None, out, err, True


class DockerRunner:
    def __init__(self, cfg: SandboxCfg, datasets_dir: str | None = None,
                 meminfo: str | Path = "/proc/meminfo"):
        self.cfg = cfg
        self.datasets_dir = datasets_dir
        self.memory = cfg.memory_limit(meminfo)

    def args(self, name: str, work: Path, argv: list[str], repo: Path | None) -> list[str]:
        c = self.cfg
        a = [c.docker, "run", "--rm", "--name", name,
             "--network", "none", "--cap-drop", "ALL",
             "--security-opt", "no-new-privileges",
             "--read-only", "--tmpfs", "/tmp:rw,size=512m",
             "--cpus", str(c.cpus), "--memory", self.memory, "--memory-swap", self.memory,
             "--pids-limit", str(c.pids),
             "-e", "HOME=/tmp", "-e", "MPLCONFIGDIR=/tmp", "-e", "PYTHONUNBUFFERED=1",
             "-v", f"{work}:/work:rw", "-w", "/work"]
        if repo:
            a += ["-v", f"{repo}:/repo:ro"]
        if self.datasets_dir and Path(self.datasets_dir).is_dir():
            a += ["-v", f"{self.datasets_dir}:/data:ro"]
        return a + [c.image] + argv

    async def run(self, work: Path, argv: list[str], *, repo: Path | None, timeout: int):
        name = f"lyra-run-{uuid.uuid4().hex[:10]}"

        async def kill():
            await _exec([self.cfg.docker, "kill", name], timeout=30)

        return await _exec(self.args(name, work, argv, repo), timeout + 10, on_timeout=kill)


class LocalRunner:
    """Tests only. No isolation at all: never used by `lyrad serve`."""

    async def run(self, work: Path, argv: list[str], *, repo: Path | None, timeout: int):
        if argv[:1] == ["python"]:
            argv = [sys.executable] + argv[1:]
        return await _exec(argv, timeout, cwd=work)


class Sandbox:
    def __init__(self, cfg: SandboxCfg, scratch: str | Path, runner: Runner):
        self.cfg = cfg
        self.scratch = Path(scratch) / "runs"
        self.runner = runner

    async def run(self, *, code: str | None = None, command: str | None = None,
                  files: dict[str, str] | None = None, repo: Path | None = None,
                  timeout: int | None = None) -> RunResult:
        if bool(code) == bool(command):
            raise ValueError("give exactly one of code or command")
        timeout = min(timeout or self.cfg.timeout_seconds, self.cfg.timeout_seconds)
        work = self.scratch / uuid.uuid4().hex[:12]
        (work / "out").mkdir(parents=True)
        try:
            for name, content in (files or {}).items():
                p = (work / name).resolve()
                if not p.is_relative_to(work.resolve()) or name.startswith("/"):
                    raise ValueError(f"bad file name {name!r}")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
            if code:
                (work / "main.py").write_text(code, encoding="utf-8")
                argv = ["python", "main.py"]
            else:
                argv = ["sh", "-c", command]
            t0 = time.monotonic()
            rc, out, err, timed_out = await self.runner.run(work, argv, repo=repo,
                                                            timeout=timeout)
            limit = self.cfg.max_output_bytes
            return RunResult(rc, out[-limit:].decode(errors="replace"),
                             err[-limit:].decode(errors="replace"), timed_out,
                             round(time.monotonic() - t0, 2), self._outputs(work / "out"))
        finally:
            shutil.rmtree(work, ignore_errors=True)

    @staticmethod
    def _outputs(out_dir: Path) -> list[dict]:
        files = []
        for p in sorted(out_dir.rglob("*")):
            if not p.is_file():
                continue
            entry = {"name": p.relative_to(out_dir).as_posix(), "bytes": p.stat().st_size}
            raw = p.read_bytes()
            if len(raw) <= INLINE_FILE_BYTES and b"\0" not in raw:
                entry["text"] = raw.decode("utf-8", errors="replace")
            files.append(entry)
        return files[:50]
