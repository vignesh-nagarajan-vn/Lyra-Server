"""Write every service's config from lyra.toml: systemd units, LiteLLM, Open WebUI."""

from __future__ import annotations

import shlex
from pathlib import Path, PurePosixPath

import yaml

from .config import LyraConfig, ModelServer

UNIT_NAMES = {"gpu0": "llama-gpu0", "gpu1": "llama-gpu1", "embeddings": "llama-embed"}


def llama_args(cfg: LyraConfig, which: str) -> list[str]:
    """The llama-server command line for one model server. Always bound to localhost."""
    s: ModelServer = cfg.model_servers[which]
    args = [
        str(PurePosixPath(cfg.paths.llama_cpp_bin) / "llama-server"),
        "--model", str(PurePosixPath(cfg.paths.models_dir) / s.model_file),
        "--alias", s.alias,
        "--host", "127.0.0.1",
        "--port", str(s.port),
        "--ctx-size", str(s.ctx),
        "--parallel", str(s.slots),
        "--n-gpu-layers", str(s.gpu_layers),
        "--device", s.device,
    ]
    if s.embedding:
        # Qwen3-Embedding pools on the last token; a whole input must fit in one batch.
        args += ["--embedding", "--pooling", "last", "--batch-size", str(s.ctx),
                 "--ubatch-size", str(s.ctx)]
    else:
        args += ["--flash-attn", "on" if s.flash_attn else "off", "--jinja", "--metrics"]
    return args + list(s.extra_args)


def llama_unit(cfg: LyraConfig, which: str) -> str:
    s = cfg.model_servers[which]
    cmd = shlex.join(llama_args(cfg, which))
    return f"""[Unit]
Description=Lyra {which} llama-server ({s.alias}, {s.model_file})
After=network-online.target
Wants=network-online.target

[Service]
User=lyra
Group=lyra
ExecStart={cmd}
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
"""


def lyrad_unit(cfg: LyraConfig) -> str:
    exe = PurePosixPath(cfg.paths.lyrad_venv) / "bin" / "lyrad"
    return f"""[Unit]
Description=Lyra daemon (MCP, jobs, power and fans)
After=network-online.target {' '.join(f'{u}.service' for u in UNIT_NAMES.values())}
Wants=network-online.target

[Service]
User=lyra
Group=lyra
EnvironmentFile={cfg.paths.env_file}
ExecStart={exe} serve --config {cfg.paths.config_file}
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectHome=read-only
StateDirectory=lyra

[Install]
WantedBy=multi-user.target
"""


def litellm_config(cfg: LyraConfig) -> dict:
    """LiteLLM model list. Keys and budgets live in LiteLLM's Postgres, not here."""
    models = []
    for s in cfg.model_servers.values():
        entry = {
            "model_name": s.alias,
            "litellm_params": {
                "model": f"openai/{s.alias}",
                "api_base": f"http://127.0.0.1:{s.port}/v1",
                "api_key": "none",
            },
        }
        if s.embedding:
            entry["model_info"] = {"mode": "embedding"}
        models.append(entry)
    return {
        "model_list": models,
        "litellm_settings": {"drop_params": True, "request_timeout": 600},
        "general_settings": {
            "master_key": "os.environ/LITELLM_MASTER_KEY",
            "database_url": "os.environ/DATABASE_URL",
        },
    }


def openwebui_env(cfg: LyraConfig) -> str:
    """Open WebUI settings. Its LiteLLM key comes from lyra.env via compose."""
    return "\n".join([
        f"OPENAI_API_BASE_URL=http://127.0.0.1:{cfg.litellm.port}/v1",
        "ENABLE_OLLAMA_API=false",
        "ENABLE_SIGNUP=false",
        "DEFAULT_USER_ROLE=pending",
        "HOST=127.0.0.1",
        "PORT=3000",
        "",
    ])


def render_all(cfg: LyraConfig) -> dict[str, str]:
    files = {f"{UNIT_NAMES[k]}.service": llama_unit(cfg, k) for k in UNIT_NAMES}
    files["lyrad.service"] = lyrad_unit(cfg)
    files["litellm.yaml"] = yaml.safe_dump(litellm_config(cfg), sort_keys=False)
    files["openwebui.env"] = openwebui_env(cfg)
    return files


def write_all(cfg: LyraConfig, out_dir: str | Path) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in render_all(cfg).items():
        p = out / name
        p.write_text(text, encoding="utf-8", newline="\n")
        written.append(p)
    return written
