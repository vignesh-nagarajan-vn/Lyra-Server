"""MI25 sensors through Linux hwmon. Paths are relative to a sysfs root so tests can fake it."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .config import FansCfg, PowerCfg

log = logging.getLogger("lyrad.hw")


def _read(p: Path) -> str | None:
    try:
        return p.read_text().strip()
    except OSError:
        return None


def _read_int(p: Path) -> int | None:
    v = _read(p)
    try:
        return int(v) if v is not None else None
    except ValueError:
        return None


def _pci_slot(device_dir: Path) -> str:
    for line in (_read(device_dir / "uevent") or "").splitlines():
        if line.startswith("PCI_SLOT_NAME="):
            return line.split("=", 1)[1]
    return device_dir.resolve().name


@dataclass
class Gpu:
    index: int
    pci: str
    hwmon: Path

    @property
    def device(self) -> Path:
        return self.hwmon / "device"

    def temps(self) -> dict[str, float]:
        """Temperatures in C keyed by hwmon label (edge, junction, mem)."""
        out = {}
        for label_file in sorted(self.hwmon.glob("temp*_label")):
            label = _read(label_file)
            raw = _read_int(label_file.with_name(label_file.name.replace("_label", "_input")))
            if label and raw is not None:
                out[label] = raw / 1000
        return out

    def power_watts(self) -> float | None:
        for name in ("power1_average", "power1_input"):
            v = _read_int(self.hwmon / name)
            if v is not None:
                return v / 1e6
        return None

    def cap_watts(self) -> float | None:
        v = _read_int(self.hwmon / "power1_cap")
        return v / 1e6 if v is not None else None

    def cap_range(self) -> tuple[float, float] | None:
        lo, hi = _read_int(self.hwmon / "power1_cap_min"), _read_int(self.hwmon / "power1_cap_max")
        return (lo / 1e6, hi / 1e6) if lo is not None and hi is not None else None

    def vram_gib(self) -> tuple[float, float] | None:
        used = _read_int(self.device / "mem_info_vram_used")
        total = _read_int(self.device / "mem_info_vram_total")
        return (used / 2**30, total / 2**30) if used is not None and total is not None else None

    def snapshot(self) -> dict:
        t = self.temps()
        vram = self.vram_gib()
        return {
            "gpu": self.index, "pci": self.pci,
            "edge_c": t.get("edge"), "junction_c": t.get("junction"), "mem_c": t.get("mem"),
            "power_w": self.power_watts(), "cap_w": self.cap_watts(),
            "vram_used_gib": round(vram[0], 2) if vram else None,
            "vram_total_gib": round(vram[1], 2) if vram else None,
        }


def find_hwmon(sysfs: str | Path, name: str) -> list[Path]:
    base = Path(sysfs) / "class" / "hwmon"
    if not base.is_dir():
        return []
    return sorted(h for h in base.iterdir() if _read(h / "name") == name)


def find_gpus(sysfs: str | Path = "/sys", order: list[str] | None = None) -> list[Gpu]:
    """amdgpu cards, in `order` (PCI addresses) if given, else sorted by PCI address."""
    found = {_pci_slot(h / "device"): h for h in find_hwmon(sysfs, "amdgpu")}
    pcis = [p for p in (order or []) if p in found] or sorted(found)
    return [Gpu(i, pci, found[pci]) for i, pci in enumerate(pcis)]


# Control: power caps, duct fans, quiet hours.

def interp(curve: list[tuple[float, float]], x: float) -> float:
    """Linear interpolation on a (temperature, duty) curve, flat beyond the ends."""
    if x <= curve[0][0]:
        return curve[0][1]
    for (t0, d0), (t1, d1) in zip(curve, curve[1:], strict=False):
        if x <= t1:
            return d0 + (d1 - d0) * (x - t0) / (t1 - t0)
    return curve[-1][1]


def in_quiet_hours(spec: str | None, now: dt.time) -> bool:
    if not spec:
        return False
    start_s, end_s = spec.split("-")
    start = dt.time(*map(int, start_s.split(":")))
    end = dt.time(*map(int, end_s.split(":")))
    if start <= end:
        return start <= now < end
    return now >= start or now < end  # wraps past midnight


class FanChip:
    """PWM channels on the motherboard's Super I/O chip (nct6775 driver)."""

    def __init__(self, hwmon: Path, channels: list[str]):
        self.hwmon = hwmon
        self.channels = channels
        self._saved = {ch: _read(hwmon / f"{ch}_enable") for ch in channels}

    def set_duty(self, pct: float) -> None:
        value = str(round(max(0.0, min(100.0, pct)) * 255 / 100))
        for ch in self.channels:
            if _read(self.hwmon / f"{ch}_enable") != "1":
                (self.hwmon / f"{ch}_enable").write_text("1")  # manual
            (self.hwmon / ch).write_text(value)

    def restore(self) -> None:
        for ch, mode in self._saved.items():
            if mode is not None:
                (self.hwmon / f"{ch}_enable").write_text(mode)


class PowerController:
    def __init__(self, power: PowerCfg, fans: FansCfg, sysfs: str | Path = "/sys",
                 clock: Callable[[], dt.datetime] = dt.datetime.now):
        self.power = power
        self.fans_cfg = fans
        self.sysfs = Path(sysfs)
        self.clock = clock
        self.gpus = find_gpus(sysfs, power.cards)
        self.fans: FanChip | None = None
        if fans.enabled:
            chips = find_hwmon(sysfs, fans.hwmon_name)
            if chips:
                self.fans = FanChip(chips[0], fans.pwm)
        self.state: dict = {}
        self.errors: list[str] = []
        if fans.enabled and not self.fans:
            self._error(f"fan chip {fans.hwmon_name!r} not found; fans stay on the BIOS curve")
        if not self.gpus:
            self._error("no amdgpu cards found")

    def _set_cap(self, gpu: Gpu, watts: float) -> float:
        rng = gpu.cap_range()
        if rng:
            watts = max(rng[0], min(rng[1], watts))
        if gpu.cap_watts() != watts:
            try:
                (gpu.hwmon / "power1_cap").write_text(str(int(watts * 1e6)))
            except OSError as e:
                self._error(f"gpu{gpu.index} power1_cap: {e}")
        return watts

    def _error(self, msg: str) -> None:
        if msg not in self.errors:
            log.warning(msg)
            self.errors.append(msg)

    def tick(self) -> dict:
        if not self.gpus:  # amdgpu may come up after lyrad at boot; keep looking
            self.gpus = find_gpus(self.sysfs, self.power.cards)
            if self.gpus:
                self.errors = [e for e in self.errors if e != "no amdgpu cards found"]
        quiet = in_quiet_hours(self.power.quiet_hours, self.clock().time())
        snaps = [g.snapshot() for g in self.gpus]
        junction = max((s["junction_c"] or 0 for s in snaps), default=0)
        mem = max((s["mem_c"] or 0 for s in snaps), default=0)
        emergency = junction >= self.power.hard_junction_c or mem >= self.power.hard_memory_c
        target = self.power.quiet_cap_watts if quiet else self.power.cap_watts
        caps = []
        for g in self.gpus:
            if emergency:
                rng = g.cap_range()
                target_g = rng[0] if rng else min(target, 90)
            else:
                target_g = target
            caps.append(self._set_cap(g, target_g))
        duty = None
        if self.fans:
            f = self.fans_cfg
            duty = max(interp(f.junction_curve, junction), interp(f.memory_curve, mem),
                       f.min_duty)
            if emergency:
                duty = 100.0
            elif quiet:
                duty = min(duty, f.quiet_max_duty)
            try:
                self.fans.set_duty(duty)
            except OSError as e:
                self._error(f"fans: {e}")
            duty = round(duty, 1)
        self.state = {"quiet": quiet, "emergency": emergency, "fan_duty": duty,
                      "fans": "lyrad" if self.fans else "bios", "caps_w": caps, "gpus": snaps,
                      "errors": self.errors[-5:]}
        return self.state

    async def run(self) -> None:
        try:
            while True:
                try:
                    self.tick()
                except Exception as e:  # noqa: BLE001 - keep controlling on bad reads
                    self._error(f"tick: {e}")
                await asyncio.sleep(self.power.tick_seconds)
        finally:
            if self.fans:
                with contextlib.suppress(OSError):
                    self.fans.restore()  # hand the fans back to the BIOS curve
