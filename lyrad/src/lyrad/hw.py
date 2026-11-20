"""MI25 sensors through Linux hwmon. Paths are relative to a sysfs root so tests can fake it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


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
