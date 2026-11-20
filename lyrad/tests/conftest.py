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
