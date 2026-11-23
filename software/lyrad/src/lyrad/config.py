"""lyra.toml schema. Secrets never live here; they come from the environment (see .env.example)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

QUIET_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")
DOCKER_MEM_RE = re.compile(r"^[1-9]\d*[kmg]$")
SANDBOX_RESERVE_MIB = 5632   # OS, Docker services, lyrad and the embedding server (~5.5 GiB)
SANDBOX_MIN_MIB = 1024


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelServer(Strict):
    """One llama-server process. `ctx` is the server total; llama-server splits it across slots."""

    model: str
    fallback: str | None = None
    use_fallback: bool = False
    alias: str
    port: int
    ctx: int
    slots: int = 1
    device: str = "Vulkan0"
    gpu_layers: int = 99
    flash_attn: bool = True
    embedding: bool = False
    extra_args: list[str] = Field(default_factory=list)

    @property
    def model_file(self) -> str:
        if self.use_fallback:
            if not self.fallback:
                raise ValueError(f"{self.alias}: use_fallback set without a fallback model")
            return self.fallback
        return self.model

    @property
    def ctx_per_slot(self) -> int:
        return self.ctx // self.slots

    @model_validator(mode="after")
    def _check(self) -> ModelServer:
        if self.slots < 1:
            raise ValueError(f"{self.alias}: slots must be at least 1")
        if self.ctx % self.slots:
            raise ValueError(
                f"{self.alias}: ctx {self.ctx} does not split evenly over {self.slots} slots"
            )
        if self.ctx_per_slot < 2048:
            raise ValueError(f"{self.alias}: {self.ctx_per_slot} tokens per slot is too small")
        if self.use_fallback and not self.fallback:
            raise ValueError(f"{self.alias}: use_fallback is set but no fallback model is given")
        return self


class ServerCfg(Strict):
    host: str = "127.0.0.1"
    port: int = 8090
    # Host headers accepted on /mcp (tailscale serve forwards the tailnet name).
    allowed_hosts: list[str] = Field(
        default_factory=lambda: ["127.0.0.1:*", "localhost:*", "lyra:*", "lyra"]
    )


class LiteLLMCfg(Strict):
    url: str = "http://127.0.0.1:4000"
    port: int = 4000


class AuthCfg(Strict):
    # litellm: bearer tokens are LiteLLM virtual keys. static: LYRA_STATIC_TOKENS, for tests only.
    mode: Literal["litellm", "static"] = "litellm"
    cache_seconds: int = 60


class Paths(Strict):
    llama_cpp_bin: str = "/opt/llama.cpp/build/bin"
    models_dir: str = "/srv/lyra/models"
    data_dir: str = "/var/lib/lyra"
    scratch_dir: str = "/var/lib/lyra/scratch"
    datasets_dir: str = "/srv/lyra/datasets"
    lyrad_venv: str = "/opt/lyra/lyrad/.venv"
    config_file: str = "/etc/lyra/lyra.toml"
    env_file: str = "/etc/lyra/lyra.env"


class PowerCfg(Strict):
    cap_watts: int = 140
    quiet_hours: str | None = "23:00-08:00"
    quiet_cap_watts: int = 110
    hard_junction_c: float = 100.0
    hard_memory_c: float = 90.0
    tick_seconds: float = 5.0
    # PCI addresses in GPU order (gpu0 first). Empty: all amdgpu cards, sorted by address.
    cards: list[str] = Field(default_factory=list)

    @field_validator("quiet_hours")
    @classmethod
    def _quiet(cls, v: str | None) -> str | None:
        if v is not None and not QUIET_RE.match(v):
            raise ValueError("quiet_hours must look like 23:00-08:00")
        return v

    @model_validator(mode="after")
    def _caps(self) -> PowerCfg:
        if not 50 <= self.cap_watts <= 300:
            raise ValueError("cap_watts must be between 50 and 300 (MI25 rating)")
        if self.quiet_cap_watts > self.cap_watts:
            raise ValueError("quiet_cap_watts cannot be above cap_watts")
        return self


Curve = list[tuple[float, float]]


class FansCfg(Strict):
    enabled: bool = True
    hwmon_name: str = "nct6795"
    pwm: list[str] = Field(default_factory=lambda: ["pwm2", "pwm3"])
    junction_curve: Curve = Field(default_factory=lambda: [(50, 25), (70, 45), (85, 75), (95, 100)])
    memory_curve: Curve = Field(default_factory=lambda: [(50, 25), (70, 50), (80, 80), (85, 100)])
    min_duty: int = 20
    quiet_max_duty: int = 55

    @field_validator("junction_curve", "memory_curve")
    @classmethod
    def _curve(cls, v: Curve) -> Curve:
        if len(v) < 2:
            raise ValueError("a fan curve needs at least two points")
        temps = [t for t, _ in v]
        duties = [d for _, d in v]
        if temps != sorted(temps) or len(set(temps)) != len(temps):
            raise ValueError("fan curve temperatures must strictly increase")
        if duties != sorted(duties) or not all(0 <= d <= 100 for d in duties):
            raise ValueError("fan curve duties must be 0-100 and never decrease")
        return v


class SandboxCfg(Strict):
    docker: str = "docker"
    image: str = "lyra-sandbox:latest"
    cpus: float = 4.0
    memory: str = "auto"   # "auto" sizes it from total RAM; or a Docker size like "6g"
    pids: int = 256
    timeout_seconds: int = 300
    max_output_bytes: int = 256_000
    allowed_classes: list[str] = Field(default_factory=lambda: ["owner"])

    @field_validator("memory")
    @classmethod
    def _memory(cls, v: str) -> str:
        if v != "auto" and not DOCKER_MEM_RE.match(v):
            raise ValueError(f'sandbox memory must be "auto" or a size like "6g" or "512m", '
                             f"not {v!r}")
        return v

    def memory_limit(self, meminfo: str | Path = "/proc/meminfo") -> str:
        """The Docker --memory value. Auto: half of RAM, but always leave SANDBOX_RESERVE_MIB
        for everything else, never under SANDBOX_MIN_MIB. 8 GB gives ~2 GiB, 16 GB ~7.75 GiB."""
        if self.memory != "auto":
            return self.memory
        total = total_ram_mib(meminfo)
        if total is None:
            return f"{SANDBOX_MIN_MIB}m"
        mib = max(SANDBOX_MIN_MIB, min(total // 2, total - SANDBOX_RESERVE_MIB))
        return f"{mib // 256 * 256}m"


def total_ram_mib(meminfo: str | Path = "/proc/meminfo") -> int | None:
    """MemTotal from /proc/meminfo in MiB, or None where there is no such file."""
    try:
        text = Path(meminfo).read_text()
    except OSError:
        return None
    m = re.search(r"^MemTotal:\s+(\d+) kB", text, re.M)
    return int(m.group(1)) // 1024 if m else None


class JobsCfg(Strict):
    retention_hours: int = 72
    max_running: int = 16
    execute_max_runs: int = 3


class RepoWatcherCfg(Strict):
    enabled: bool = False
    repos: list[str] = Field(default_factory=list)
    interval_minutes: int = 30
    max_diff_chars: int = 60_000
    max_reviews_per_poll: int = 5

    @field_validator("repos")
    @classmethod
    def _repos(cls, v: list[str]) -> list[str]:
        for r in v:
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", r):
                raise ValueError(f"repo {r!r} must look like owner/name")
        return v


class NotesDigestCfg(Strict):
    enabled: bool = False
    path: str = "/srv/lyra/notes"
    interval_minutes: int = 60
    extensions: list[str] = Field(default_factory=lambda: [".md", ".txt"])
    max_file_chars: int = 40_000


class WorkflowsCfg(Strict):
    repo_watcher: RepoWatcherCfg = Field(default_factory=RepoWatcherCfg)
    notes_digest: NotesDigestCfg = Field(default_factory=NotesDigestCfg)


GpuMode = Literal["dgpu", "sgpu"]


class GpusCfg(Strict):
    # dgpu: main model on GPU 0, bulk model on GPU 1 (the normal build).
    # sgpu: one card; GPU 0's model also serves the bulk lane and the lyra-bulk alias.
    # auto: sgpu when exactly one amdgpu card is present, dgpu otherwise.
    mode: Literal["auto", "dgpu", "sgpu"] = "auto"


def _gpu0() -> ModelServer:
    return ModelServer(
        model="gemma-4-26B-A4B-it-qat-q4_0.gguf",
        fallback="gpt-oss-20b-MXFP4.gguf",
        alias="lyra-main",
        port=8080,
        ctx=32768,
        slots=1,
        device="Vulkan0",
    )


def _gpu1() -> ModelServer:
    return ModelServer(
        model="gemma-4-E4B-it-Q8_0.gguf",
        alias="lyra-bulk",
        port=8081,
        ctx=65536,
        slots=4,
        device="Vulkan1",
    )


def _embeddings() -> ModelServer:
    return ModelServer(
        model="Qwen3-Embedding-0.6B-Q8_0.gguf",
        alias="lyra-embed",
        port=8082,
        ctx=8192,
        slots=1,
        device="none",
        gpu_layers=0,
        flash_attn=False,
        embedding=True,
    )


class LyraConfig(Strict):
    server: ServerCfg = Field(default_factory=ServerCfg)
    litellm: LiteLLMCfg = Field(default_factory=LiteLLMCfg)
    auth: AuthCfg = Field(default_factory=AuthCfg)
    paths: Paths = Field(default_factory=Paths)
    gpu0: ModelServer = Field(default_factory=_gpu0)
    gpu1: ModelServer = Field(default_factory=_gpu1)
    embeddings: ModelServer = Field(default_factory=_embeddings)
    power: PowerCfg = Field(default_factory=PowerCfg)
    fans: FansCfg = Field(default_factory=FansCfg)
    sandbox: SandboxCfg = Field(default_factory=SandboxCfg)
    jobs: JobsCfg = Field(default_factory=JobsCfg)
    workflows: WorkflowsCfg = Field(default_factory=WorkflowsCfg)
    gpus: GpusCfg = Field(default_factory=GpusCfg)
    _detected: GpuMode | None = PrivateAttr(default=None)

    @property
    def mode(self) -> GpuMode:
        """The GPU mode in effect: the configured one, else the detected one, else dgpu."""
        if self.gpus.mode != "auto":
            return self.gpus.mode
        return self._detected or "dgpu"

    @property
    def single(self) -> bool:
        return self.mode == "sgpu"

    def set_card_count(self, cards: int) -> GpuMode:
        """Record how many amdgpu cards are present; only matters when [gpus] mode is auto."""
        self._detected = "sgpu" if cards == 1 else "dgpu"
        return self.mode

    @property
    def model_servers(self) -> dict[str, ModelServer]:
        """The llama-server processes that run in the current mode."""
        if self.single:
            return {"gpu0": self.gpu0, "embeddings": self.embeddings}
        return {"gpu0": self.gpu0, "gpu1": self.gpu1, "embeddings": self.embeddings}

    @property
    def lane_servers(self) -> dict[str, ModelServer]:
        """Which server each lyrad lane uses. In sgpu the bulk lane shares GPU 0."""
        return {"main": self.gpu0, "bulk": self.gpu0 if self.single else self.gpu1,
                "embed": self.embeddings}

    @model_validator(mode="after")
    def _unique(self) -> LyraConfig:
        servers = [self.gpu0, self.gpu1, self.embeddings]
        ports = [s.port for s in servers] + [self.server.port, self.litellm.port]
        if len(set(ports)) != len(ports):
            raise ValueError(f"ports must be unique, got {ports}")
        aliases = [s.alias for s in servers]
        if len(set(aliases)) != len(aliases):
            raise ValueError("model aliases must be unique")
        if not self.embeddings.embedding:
            raise ValueError("[embeddings] must set embedding = true")
        return self


def load_config(path: str | Path, sysfs: str | Path | None = None,
                mode: str | None = None) -> LyraConfig:
    """Load lyra.toml, filling missing tables from the defaults above.

    `mode` overrides [gpus] mode. With `sysfs`, an auto mode is resolved from the amdgpu
    cards found there; without it, auto means dgpu."""
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    defaults = LyraConfig().model_dump()
    for key in ("gpu0", "gpu1", "embeddings"):
        if key in raw:
            raw[key] = {**defaults[key], **raw[key]}
    if mode:
        raw["gpus"] = {**raw.get("gpus", {}), "mode": mode}
    cfg = LyraConfig.model_validate(raw)
    if sysfs is not None and cfg.gpus.mode == "auto":
        from .hw import find_gpus

        cfg.set_card_count(len(find_gpus(sysfs, cfg.power.cards)))
    return cfg
