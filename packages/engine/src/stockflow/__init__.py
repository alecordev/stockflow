"""Stockflow: system-dynamics models in YAML, TOML or JSON.

>>> import stockflow as sf
>>> model = sf.compile_model(sf.load("examples/predator-prey.yaml"))  # doctest: +SKIP
>>> sf.run(model, {"predation_rate": 0.02}).frame  # doctest: +SKIP
"""

from .analysis import run_optimization, run_sensitivity
from .compiler import CompiledModel, compile_model
from .decisions import run_calibration, run_policy, run_tests
from .errors import (
    Cancelled,
    ExpressionError,
    Issue,
    ModelError,
    SimulationError,
    StockflowError,
)
from .loader import dumps, load, loads
from .modules import flatten
from .results import RunOutput
from .schema import Model
from .simulate import SimulationResult, run, run_batch, run_scenarios, with_decisions

__version__ = "0.1.0"
__all__ = [
    "Cancelled",
    "CompiledModel",
    "ExpressionError",
    "Issue",
    "Model",
    "ModelError",
    "RunOutput",
    "SimulationError",
    "SimulationResult",
    "StockflowError",
    "compile_model",
    "dumps",
    "flatten",
    "load",
    "loads",
    "run",
    "run_batch",
    "run_calibration",
    "run_optimization",
    "run_policy",
    "run_scenarios",
    "run_sensitivity",
    "run_tests",
    "with_decisions",
]
