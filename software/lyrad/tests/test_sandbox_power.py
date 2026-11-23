import datetime as dt
from pathlib import Path

import pytest
from conftest import set_temp
from pydantic import ValidationError

from lyrad.config import SandboxCfg
from lyrad.hw import PowerController, in_quiet_hours, interp
from lyrad.sandbox import DockerRunner, LocalRunner, Sandbox

pytestmark = pytest.mark.anyio


def meminfo(tmp_path, kib):
    p = tmp_path / "meminfo"
    p.write_text(f"MemTotal:       {kib} kB\nMemFree:         123456 kB\n")
    return p


def test_docker_args_are_locked_down(example_cfg, tmp_path):
    (tmp_path / "data").mkdir()
    r = DockerRunner(example_cfg.sandbox, str(tmp_path / "data"),
                     meminfo=meminfo(tmp_path, 7_990_000))
    a = r.args("lyra-run-x", Path("/w"), ["python", "main.py"], Path("/r"))
    s = " ".join(a)
    for flag in ("--network none", "--cap-drop ALL", "--security-opt no-new-privileges",
                 "--read-only", "--pids-limit 256", "--memory 2048m",
                 "--memory-swap 2048m", "--rm"):
        assert flag in s
    assert f"{Path('/r')}:/repo:ro" in a and f"{tmp_path / 'data'}:/data:ro" in a
    assert a[-3:] == ["lyra-sandbox:latest", "python", "main.py"]


async def test_sandbox_timeout_and_validation(example_cfg, tmp_path):
    sb = Sandbox(example_cfg.sandbox, tmp_path, LocalRunner())
    r = await sb.run(code="import time\ntime.sleep(5)", timeout=1)
    assert r.timed_out and r.exit_code is None
    r = await sb.run(code="import sys\nprint(open('in.csv').read().strip())\nsys.exit(3)",
                     files={"in.csv": "a,b"})
    assert r.exit_code == 3 and r.stdout.strip() == "a,b"
    with pytest.raises(ValueError):
        await sb.run(code="1", files={"../escape.txt": "x"})
    with pytest.raises(ValueError):
        await sb.run(code="1", command="ls")
    assert not list((tmp_path / "runs").iterdir())  # run folders are removed


def test_interp_and_quiet_hours():
    curve = [(50, 25), (70, 45), (95, 100)]
    assert interp(curve, 40) == 25 and interp(curve, 60) == 35 and interp(curve, 99) == 100
    assert in_quiet_hours("23:00-08:00", dt.time(23, 30))
    assert in_quiet_hours("23:00-08:00", dt.time(7, 59))
    assert not in_quiet_hours("23:00-08:00", dt.time(8, 0))
    assert in_quiet_hours("13:00-14:00", dt.time(13, 30))
    assert not in_quiet_hours(None, dt.time(0, 0))


def _clock(h, m=0):
    return lambda: dt.datetime(2026, 11, 20, h, m)


def _cap(sysfs, i):
    return int((sysfs / "class" / "hwmon" / f"hwmon{i + 2}" / "power1_cap").read_text()) / 1e6


def _pwm(sysfs, ch="pwm2"):
    return int((sysfs / "class" / "hwmon" / "hwmon1" / ch).read_text())


def test_power_normal_quiet_and_emergency(example_cfg, sysfs):
    pc = PowerController(example_cfg.power, example_cfg.fans, sysfs, _clock(14))
    s = pc.tick()
    assert not s["quiet"] and not s["emergency"]
    assert _cap(sysfs, 0) == 140 and _cap(sysfs, 1) == 140
    # junction 61 C -> junction curve 36%, memory 56 C -> 32.5%
    assert s["fan_duty"] == 36.0
    assert (sysfs / "class" / "hwmon" / "hwmon1" / "pwm2_enable").read_text() == "1"
    assert _pwm(sysfs) == round(36.0 * 255 / 100)
    assert (sysfs / "class" / "hwmon" / "hwmon1" / "pwm1_enable").read_text() == "2\n"

    set_temp(sysfs, 1, "junction", 92)
    pc.clock = _clock(23, 30)
    s = pc.tick()
    assert s["quiet"] and _cap(sysfs, 0) == 110 and s["fan_duty"] == 55  # quiet ceiling

    set_temp(sysfs, 0, "mem", 91)
    s = pc.tick()
    assert s["emergency"] and s["fan_duty"] == 100 and _cap(sysfs, 1) == 90  # card minimum


def test_power_without_fan_chip(example_cfg, tmp_path):
    from conftest import make_sysfs

    sysfs = make_sysfs(tmp_path / "sys", fan_chip=None)
    pc = PowerController(example_cfg.power, example_cfg.fans, sysfs, _clock(12))
    s = pc.tick()
    assert s["fans"] == "bios" and s["fan_duty"] is None and _cap(sysfs, 0) == 140
    assert any("not found" in e for e in s["errors"])


async def test_power_run_restores_fans(example_cfg, sysfs):
    import asyncio

    example_cfg.power.tick_seconds = 0.01
    pc = PowerController(example_cfg.power, example_cfg.fans, sysfs, _clock(12))
    t = asyncio.create_task(pc.run())
    await asyncio.sleep(0.05)
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    assert (sysfs / "class" / "hwmon" / "hwmon1" / "pwm2_enable").read_text() == "2"


@pytest.mark.parametrize("kib, want", [
    (7_990_000, "2048m"),     # 8 GB stick: total minus the 5.5 GiB reserve
    (16_300_000, "7936m"),    # 16 GB: half of RAM
    (32_800_000, "15872m"),   # 32 GB: half of RAM
    (4_000_000, "1024m"),     # tiny box: the floor
])
def test_sandbox_memory_auto_follows_ram(kib, want, tmp_path):
    assert SandboxCfg().memory_limit(meminfo(tmp_path, kib)) == want


def test_sandbox_memory_fixed_and_fallback(tmp_path):
    assert SandboxCfg(memory="6g").memory_limit(meminfo(tmp_path, 7_990_000)) == "6g"
    assert SandboxCfg().memory_limit(tmp_path / "missing") == "1024m"
    for bad in ("6", "6gb", "0g", "lots"):
        with pytest.raises(ValidationError):
            SandboxCfg(memory=bad)
