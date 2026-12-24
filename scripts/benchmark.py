"""Measure the engine: ``uv run python scripts/benchmark.py``. Takes about half a minute.

Times are the best of several repetitions, after the compiled time loop was loaded.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import numpy as np

import stockflow as sf
from stockflow import simulate
from stockflow.decisions import run_calibration
from stockflow.schema import Model

EXAMPLES = Path(__file__).parents[1] / "examples"


def best(action: Callable[[], object], repeat: int = 3) -> float:
    times = []
    for _ in range(repeat):
        began = time.perf_counter()
        action()
        times.append(time.perf_counter() - began)
    return min(times) * 1000


def show(name: str, milliseconds: float) -> None:
    print(f"{name:52s} {milliseconds:10.1f} ms", flush=True)


def regions(count: int) -> Model:
    """Epidemics in many regions that infect each other."""
    dims = {"dims": ["r"]}
    return Model.model_validate(
        {
            "name": "regions",
            "time": {"stop": 100, "step": 0.1, "method": "rk4"},
            "dimensions": {"r": [f"r{i}" for i in range(count)]},
            "constants": {"rate": 0.4, "recovery": 0.2, "people": 1000 * count},
            "stocks": {
                "healthy": {**dims, "initial": 999, "outflows": ["infection"]},
                "ill": {**dims, "initial": 1, "inflows": ["infection"], "outflows": ["cure"]},
            },
            "flows": {
                "infection": {**dims, "equation": "rate * healthy[r] * sum(ill[:]) / people"},
                "cure": {**dims, "equation": "recovery * ill[r]"},
            },
        }
    )


def brusselator(count: int) -> Model:
    """A reaction that oscillates and spreads: two stocks in each of ``count / 2`` cells."""
    cells = count // 2
    speed = repr((cells + 1) ** 2 / 50)
    stocks: dict[str, dict[str, object]] = {}
    for i in range(cells):

        def spread(name: str, end: str, i: int = i) -> str:
            left = f"{name}{i - 1}" if i else end
            right = f"{name}{i + 1}" if i < cells - 1 else end
            return f"{speed} * ({left} - 2 * {name}{i} + {right})"

        used = f"u{i} ** 2 * v{i}"
        start = 1 + float(np.sin(2 * np.pi * (i + 1) / (cells + 1)))
        flow = f"1 + {used} - 4 * u{i} + {spread('u', '1')}"
        stocks[f"u{i}"] = {"initial": start, "net_flow": flow}
        stocks[f"v{i}"] = {"initial": 3, "net_flow": f"3 * u{i} - {used} + {spread('v', '3')}"}
    time = {"stop": 10, "method": "stiff"}
    return Model.model_validate({"name": "brusselator", "time": time, "stocks": stocks})


def groups() -> None:
    """Agents and discrete events, by both versions of the code."""
    for name, varied in (("contagion-network", "infectivity"), ("clinic", "visit_duration")):
        compiled = sf.compile_model(sf.load(EXAMPLES / f"{name}.yaml"))
        output = compiled.outputs[0]
        pays = simulate._compile_pays
        for text, native in (("in Python", False), ("as machine code", True)):
            simulate._compile_pays = lambda *_, native=native: native  # type: ignore[misc]
            sf.run(compiled)
            show(f"{name}, one run {text}", best(lambda c=compiled: sf.run(c)))  # type: ignore[misc]
        simulate._compile_pays = pays
        values = {varied: np.full(1000, compiled.constants[varied])}
        elapsed = best(
            lambda c=compiled, v=values, o=output: simulate.run_batch(c, v, [o])  # type: ignore[misc]
        )
        show(f"{name}, batch of 1,000 runs", elapsed)


def main() -> None:
    simulate.warm_up()
    epidemic = sf.compile_model(sf.load(EXAMPLES / "epidemic.yaml"))
    show("epidemic, one run in Python (800 steps, rk4)", best(lambda: sf.run(epidemic), 10))
    show("epidemic, compile to machine code", best(lambda: epidemic.native, 1))
    show("epidemic, one run as machine code", best(lambda: sf.run(epidemic), 10))
    for runs in (1000, 10_000, 100_000):
        values = {"infectivity": np.linspace(0.02, 0.08, runs)}
        elapsed = best(
            lambda values=values: simulate.run_batch(epidemic, values, ["infected"])  # type: ignore[misc]
        )
        show(f"epidemic, batch of {runs:,} runs", elapsed)
    fit = epidemic.model.optimization["calibrate"]
    show("epidemic, calibration by optimisation", best(lambda: sf.run_optimization(epidemic, fit)))
    posterior = epidemic.model.calibration["transmission"]
    show("epidemic, Bayesian calibration", best(lambda: run_calibration(epidemic, posterior)))
    for count in (100, 400):
        model = regions(count)
        show(f"{count} regions, check and order", best(lambda m=model: sf.compile_model(m), 1))  # type: ignore[misc]
        compiled = sf.compile_model(model)
        show(f"{count} regions, 1,000 steps in Python", best(lambda c=compiled: sf.run(c), 1))  # type: ignore[misc]
        show(f"{count} regions, compile to machine code", best(lambda c=compiled: c.native, 1))  # type: ignore[misc]
        show(f"{count} regions, 1,000 steps as machine code", best(lambda c=compiled: sf.run(c)))  # type: ignore[misc]
    groups()
    for count in (100, 400, 1600):
        compiled = sf.compile_model(brusselator(count))
        sf.run(compiled)  # compiles
        name = f"reaction and diffusion, {count:,} stocks, implicit"
        show(name, best(lambda c=compiled: sf.run(c)))  # type: ignore[misc]


if __name__ == "__main__":
    main()
