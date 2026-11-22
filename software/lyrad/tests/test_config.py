import pytest
from pydantic import ValidationError

from lyrad.config import LyraConfig, ModelServer, PowerCfg, load_config


def test_example_loads(example_cfg):
    assert example_cfg.gpu0.alias == "lyra-main"
    assert example_cfg.gpu1.ctx_per_slot == 16384
    assert example_cfg.embeddings.embedding
    assert example_cfg.fans.junction_curve[0] == (50, 25)


def test_defaults_match_example(example_cfg):
    assert LyraConfig().gpu1.ctx == example_cfg.gpu1.ctx


def test_partial_table_keeps_defaults(tmp_path):
    p = tmp_path / "lyra.toml"
    p.write_text("[gpu1]\nslots = 2\n")
    cfg = load_config(p)
    assert cfg.gpu1.slots == 2 and cfg.gpu1.ctx_per_slot == 32768
    assert cfg.gpu1.alias == "lyra-bulk"


def test_uneven_slots_rejected():
    with pytest.raises(ValidationError, match="split evenly"):
        ModelServer(model="m", alias="a", port=1, ctx=10000, slots=3)


def test_fallback_switch():
    s = ModelServer(model="a.gguf", fallback="b.gguf", use_fallback=True, alias="x", port=1,
                    ctx=4096)
    assert s.model_file == "b.gguf"
    with pytest.raises(ValidationError):
        ModelServer(model="a.gguf", use_fallback=True, alias="x", port=1, ctx=4096)


@pytest.mark.parametrize("bad", ["23:00", "25:00-01:00", "11pm-8am"])
def test_quiet_hours_format(bad):
    with pytest.raises(ValidationError):
        PowerCfg(quiet_hours=bad)


def test_quiet_cap_not_above_cap():
    with pytest.raises(ValidationError):
        PowerCfg(cap_watts=120, quiet_cap_watts=130)


def test_duplicate_ports_rejected(tmp_path):
    p = tmp_path / "lyra.toml"
    p.write_text("[gpu1]\nport = 8080\n")
    with pytest.raises(ValidationError, match="unique"):
        load_config(p)


def test_unknown_key_rejected(tmp_path):
    p = tmp_path / "lyra.toml"
    p.write_text("[power]\ncap_wats = 140\n")
    with pytest.raises(ValidationError):
        load_config(p)


def test_bad_fan_curve(tmp_path):
    p = tmp_path / "lyra.toml"
    p.write_text("[fans]\njunction_curve = [[70, 50], [50, 25]]\n")
    with pytest.raises(ValidationError, match="increase"):
        load_config(p)


def test_gpu_mode_defaults_to_dgpu(example_cfg):
    assert example_cfg.gpus.mode == "auto" and example_cfg.mode == "dgpu"
    assert set(example_cfg.model_servers) == {"gpu0", "gpu1", "embeddings"}
    assert example_cfg.lane_servers["bulk"] is example_cfg.gpu1


def test_gpu_mode_auto_from_card_count(tmp_path):
    from conftest import EXAMPLE, make_sysfs

    one = make_sysfs(tmp_path / "one", gpus=("0000:03:00.0",))
    two = make_sysfs(tmp_path / "two")
    none = make_sysfs(tmp_path / "none", gpus=())
    assert load_config(EXAMPLE, sysfs=one).mode == "sgpu"
    assert load_config(EXAMPLE, sysfs=two).mode == "dgpu"
    assert load_config(EXAMPLE, sysfs=none).mode == "dgpu"  # no driver yet: assume the full build
    single = load_config(EXAMPLE, sysfs=one)
    assert set(single.model_servers) == {"gpu0", "embeddings"}
    assert single.lane_servers["bulk"] is single.gpu0


def test_gpu_mode_setting_wins(tmp_path):
    from conftest import make_sysfs

    one = make_sysfs(tmp_path / "one", gpus=("0000:03:00.0",))
    p = tmp_path / "lyra.toml"
    p.write_text('[gpus]\nmode = "dgpu"\n')
    assert load_config(p, sysfs=one).mode == "dgpu"
    assert load_config(p, sysfs=one, mode="sgpu").mode == "sgpu"
    p.write_text('[gpus]\nmode = "three"\n')
    with pytest.raises(ValueError):
        load_config(p)
