import yaml

from lyrad.cli import main
from lyrad.generate import litellm_config, llama_args, render_all, write_all


def test_gpu_args(example_cfg):
    a = llama_args(example_cfg, "gpu0")
    assert a[0] == "/opt/llama.cpp/build/bin/llama-server"
    assert a[a.index("--model") + 1] == "/srv/lyra/models/gemma-4-26B-A4B-it-qat-q4_0.gguf"
    assert a[a.index("--host") + 1] == "127.0.0.1"
    assert a[a.index("--ctx-size") + 1] == "32768"
    assert a[a.index("--flash-attn") + 1] == "on"
    b = llama_args(example_cfg, "gpu1")
    assert b[b.index("--ctx-size") + 1] == "65536" and b[b.index("--parallel") + 1] == "4"


def test_fallback_model_used(example_cfg):
    example_cfg.gpu0.use_fallback = True
    a = llama_args(example_cfg, "gpu0")
    assert a[a.index("--model") + 1].endswith("gpt-oss-20b-MXFP4.gguf")


def test_embedding_args(example_cfg):
    a = llama_args(example_cfg, "embeddings")
    assert "--embedding" in a and a[a.index("--pooling") + 1] == "last"
    assert "--flash-attn" not in a
    assert a[a.index("--device") + 1] == "none"


def test_litellm_models(example_cfg):
    c = litellm_config(example_cfg)
    names = [m["model_name"] for m in c["model_list"]]
    assert names == ["lyra-main", "lyra-bulk", "lyra-embed"]
    assert c["model_list"][1]["litellm_params"]["api_base"] == "http://127.0.0.1:8081/v1"
    assert c["model_list"][2]["model_info"] == {"mode": "embedding"}
    assert c["general_settings"]["master_key"].startswith("os.environ/")


def test_render_has_no_secrets(example_cfg):
    files = render_all(example_cfg)
    assert set(files) == {"llama-gpu0.service", "llama-gpu1.service", "llama-embed.service",
                          "lyrad.service", "litellm.yaml", "openwebui.env"}
    yaml.safe_load(files["litellm.yaml"])
    assert "EnvironmentFile=/etc/lyra/lyra.env" in files["lyrad.service"]
    assert "User=lyra" in files["llama-gpu0.service"]


def test_write_all(example_cfg, tmp_path):
    paths = write_all(example_cfg, tmp_path)
    assert len(paths) == 6
    assert b"\r\n" not in (tmp_path / "lyrad.service").read_bytes()


def test_cli_check_and_gen(tmp_path, capsys):
    from conftest import EXAMPLE

    assert main(["--config", str(EXAMPLE), "check"]) == 0
    assert "config OK" in capsys.readouterr().out
    assert main(["--config", str(EXAMPLE), "gen", "--out", str(tmp_path)]) == 0
    assert (tmp_path / "litellm.yaml").exists()


def test_cli_bad_config(tmp_path, capsys):
    p = tmp_path / "lyra.toml"
    p.write_text("[power]\ncap_watts = 999\n")
    assert main(["--config", str(p), "check"]) == 1
    assert "cap_watts" in capsys.readouterr().err
