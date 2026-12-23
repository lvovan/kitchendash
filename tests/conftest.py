from dataclasses import replace

import pytest

from kitchendash.config import Config, Storage


@pytest.fixture
def config(tmp_path):
    return replace(
        Config(),
        source=tmp_path / "config.yaml",
        storage=Storage(state_dir=str(tmp_path / "state")),
    )
