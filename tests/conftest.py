from pathlib import Path

import pytest

from app import loader

SAMPLE = (Path(__file__).parent.parent / "data" / "sample.xlsx").read_bytes()


@pytest.fixture
def register():
    return loader.load(SAMPLE)
