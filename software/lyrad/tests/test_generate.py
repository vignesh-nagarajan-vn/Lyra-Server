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
                          "lyrad.service", "litellm.yaml", "openwebui.env", "llama-units",
                          "gpu-mode"}
    assert files["llama-units"] == "llama-gpu0\nllama-gpu1\nllama-embed\n"
    assert files["gpu-mode"] == "dgpu\n"
    yaml.safe_load(files["litellm.yaml"])
    assert "EnvironmentFile=/etc/lyra/lyra.env" in files["lyrad.service"]
    assert "StateDirectoryMode=0750" in files["lyrad.service"]  # the db holds job keys
    assert "User=lyra" in files["llama-gpu0.service"]


def test_write_all(example_cfg, tmp_path):
    paths = write_all(example_cfg, tmp_path)
    assert len(paths) == 8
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


# sgpu: one card, no bulk server; lyra-bulk still exists and points at GPU 0.

def test_sgpu_render(example_cfg):
    example_cfg.gpus.mode = "sgpu"
    files = render_all(example_cfg)
    assert "llama-gpu1.service" not in files
    assert files["llama-units"] == "llama-gpu0\nllama-embed\n"
    assert files["gpu-mode"] == "sgpu\n"
    assert "llama-gpu1" not in files["lyrad.service"]


def test_sgpu_litellm_routes_bulk_to_gpu0(example_cfg):
    example_cfg.gpus.mode = "sgpu"
    c = litellm_config(example_cfg)
    names = [m["model_name"] for m in c["model_list"]]
    assert names == ["lyra-main", "lyra-bulk", "lyra-embed"]
    bulk = c["model_list"][1]["litellm_params"]
    assert bulk["api_base"] == "http://127.0.0.1:8080/v1" and bulk["model"] == "openai/lyra-main"


def test_write_all_drops_stale_bulk_unit(example_cfg, tmp_path):
    write_all(example_cfg, tmp_path)
    assert (tmp_path / "llama-gpu1.service").exists()
    example_cfg.gpus.mode = "sgpu"
    write_all(example_cfg, tmp_path)
    assert not (tmp_path / "llama-gpu1.service").exists()


def test_cli_mode_from_cards_and_flag(tmp_path, capsys):
    from conftest import EXAMPLE, make_sysfs

    one = make_sysfs(tmp_path / "one", gpus=("0000:03:00.0",))
    two = make_sysfs(tmp_path / "two")
    base = ["--config", str(EXAMPLE)]
    assert main([*base, "--sysfs", str(one), "check"]) == 0
    assert "gpu mode: sgpu" in capsys.readouterr().out
    assert main([*base, "--sysfs", str(two), "check"]) == 0
    assert "gpu mode: dgpu" in capsys.readouterr().out
    assert main([*base, "--sysfs", str(one), "--gpus", "dgpu", "check"]) == 0
    assert "gpu mode: dgpu" in capsys.readouterr().out
    out = tmp_path / "gen"
    assert main([*base, "--sysfs", str(one), "gen", "--out", str(out)]) == 0
    assert (out / "gpu-mode").read_text() == "sgpu\n"
    assert not (out / "llama-gpu1.service").exists()
