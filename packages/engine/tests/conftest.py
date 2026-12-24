from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from stockflow.compiler import CompiledModel, compile_model
from stockflow.loader import build_model


@pytest.fixture(scope="session")
def examples() -> Path:
    return Path(__file__).parents[3] / "examples"


@pytest.fixture
def make() -> Callable[..., CompiledModel]:
    """Compile a small model from keyword sections."""

    def build(**sections: Any) -> CompiledModel:
        return compile_model(build_model({"name": "test", **sections}))

    return build
