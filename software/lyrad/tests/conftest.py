from pathlib import Path

import pytest

from lyrad.config import LyraConfig, load_config

EXAMPLE = Path(__file__).resolve().parents[1] / "lyra.example.toml"


@pytest.fixture
def example_cfg() -> LyraConfig:
    return load_config(EXAMPLE)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def make_sysfs(root, gpus=("0000:03:00.0", "0000:06:00.0"), fan_chip="nct6795"):
    """Fake /sys with amdgpu hwmon dirs and a Super I/O fan chip."""
    hw = root / "class" / "hwmon"
    for i, pci in enumerate(gpus):
        h = hw / f"hwmon{i + 2}"
        dev = h / "device"
        dev.mkdir(parents=True)
        (h / "name").write_text("amdgpu\n")
        (dev / "uevent").write_text(f"DRIVER=amdgpu\nPCI_SLOT_NAME={pci}\n")
        for n, (label, mc) in enumerate([("edge", 45000), ("junction", 60000),
                                         ("mem", 55000)], 1):
            (h / f"temp{n}_label").write_text(label + "\n")
            (h / f"temp{n}_input").write_text(f"{mc + i * 1000}\n")
        (h / "power1_average").write_text("120000000\n")
        (h / "power1_cap").write_text("220000000\n")
        (h / "power1_cap_min").write_text("90000000\n")
        (h / "power1_cap_max").write_text("300000000\n")
        (dev / "mem_info_vram_used").write_text(str(14 * 2**30) + "\n")
        (dev / "mem_info_vram_total").write_text(str(16 * 2**30) + "\n")
    if fan_chip:
        f = hw / "hwmon1"
        f.mkdir(parents=True)
        (f / "name").write_text(fan_chip + "\n")
        for ch in ("pwm1", "pwm2", "pwm3"):
            (f / ch).write_text("128\n")
            (f / f"{ch}_enable").write_text("2\n")
    return root


@pytest.fixture
def sysfs(tmp_path):
    return make_sysfs(tmp_path / "sys")


def set_temp(sysfs_root, gpu_index, label, celsius):
    """Change one fake GPU temperature (gpu_index 0 is hwmon2)."""
    h = sysfs_root / "class" / "hwmon" / f"hwmon{gpu_index + 2}"
    for lf in h.glob("temp*_label"):
        if lf.read_text().strip() == label:
            lf.with_name(lf.name.replace("_label", "_input")).write_text(f"{int(celsius * 1000)}\n")
            return
    raise KeyError(label)
