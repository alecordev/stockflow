"""Run compiled models: single runs, scenarios, and batches of runs."""

from __future__ import annotations

import math
import os
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextlib import nullcontext
from dataclasses import dataclass
from functools import partial
from time import monotonic
from typing import Any

import numpy as np
import pandas as pd
from pydantic import ValidationError

from .compiler import FILENAME, CompiledModel, Program, compile_model
from .errors import Issue, ModelError, SimulationError, StockflowError
from .integrate import make_stepper
from .schema import Model, TimeSpec, Variable
from .sparse import no_pattern

MAX_VALUES = 50_000_000

Progress = Callable[[float], None]
"""Called with the completed fraction. It may raise :class:`~stockflow.errors.Cancelled`."""


@dataclass(slots=True)
class SimulationResult:
    """One run: a table of every visible variable indexed by time."""

    name: str
    title: str
    frame: pd.DataFrame
    parameters: dict[str, float]
    time: TimeSpec

    def summary(self) -> pd.DataFrame:
        frame = self.frame
        return pd.DataFrame(
            {
                "initial": frame.iloc[0],
                "final": frame.iloc[-1],
                "min": frame.min(),
                "max": frame.max(),
                "mean": frame.mean(),
            }
        )


def override_time(time: TimeSpec, changes: Mapping[str, Any] | None) -> TimeSpec:
    """A validated copy of the time settings with some fields replaced."""
    if not changes:
        return time
    merged = {**time.model_dump(), **{k: v for k, v in changes.items() if v is not None}}
    try:
        return TimeSpec.model_validate(merged)
    except ValidationError as error:
        raise ModelError(
            [
                Issue(
                    ".".join(["time", *map(str, e["loc"])]), e["msg"].removeprefix("Value error, ")
                )
                for e in error.errors()
            ]
        ) from error


def check_size(time: TimeSpec, series: int) -> None:
    """Refuse runs whose saved values would not reasonably fit in memory."""
    points = time.steps // time.save_every + 1
    if points * series > MAX_VALUES:
        message = f"the run would save {points * series:,} values (max {MAX_VALUES:,})"
        raise ModelError([Issue("time.save_step", f"{message}: use a larger save_step")])


def time_limit(seconds: float) -> Progress:
    """A ``progress`` that ends a run with :class:`StockflowError` when the time is up."""
    end = monotonic() + seconds

    def check(_: float) -> None:
        if monotonic() > end:
            raise StockflowError(f"the simulation takes longer than {seconds:g} seconds")

    return check


def merge_constants(
    compiled: CompiledModel, overrides: Mapping[str, float] | None
) -> dict[str, float]:
    """Model constants with overrides applied; unknown names and bad numbers are errors."""
    values = compiled.constants
    issues = []
    for name, value in (overrides or {}).items():
        if name not in values:
            issues.append(Issue(f"overrides.{name}", f"'{name}' is not a constant of this model"))
        elif not math.isfinite(value):
            issues.append(Issue(f"overrides.{name}", "must be a finite number"))
        else:
            values[name] = float(value)
    if issues:
        raise ModelError(issues)
    return values


def _locate(error: BaseException, program: Program) -> str:
    """Name of the variable whose generated line raised the error."""
    owner = ""
    trace = error.__traceback__
    while trace is not None:
        if trace.tb_frame.f_code.co_filename == FILENAME:
            owner = program.lines.get(trace.tb_lineno, owner)
        trace = trace.tb_next
    return owner


def _explain(error: BaseException, program: Program, time: float) -> SimulationError:
    reasons: list[tuple[type[BaseException], str]] = [
        (ZeroDivisionError, "division by zero (zidz or xidz handle zero denominators)"),
        (OverflowError, "the value grew too large"),
        (ValueError, "a function got a value outside its domain"),
    ]
    reason = next((text for kind, text in reasons if isinstance(error, kind)), str(error))
    owner = _locate(error, program)
    where = f"'{owner}'" if owner and not owner.startswith("#") else "a delay or smooth function"
    return SimulationError(f"cannot compute {where} at time {time:g}: {reason}")


def _lag(delay: Any, time: TimeSpec) -> np.ndarray:
    """Length of a fixed delay in steps. One beyond the end needs no more memory than the run."""
    delays = np.asarray(delay, dtype=float)
    if not np.isfinite(delays).all() or (delays < 0).any():
        raise SimulationError("a delay_fixed time must be zero or positive")
    return np.clip(np.rint(delays / time.step), 1, time.steps + 1)


class _Memory:
    """Values held during a step: noise draws, fixed delays and samples."""

    def __init__(
        self, compiled: CompiledModel, seed: int, size: int | None, draw: bool = True
    ) -> None:
        self.kinds = [compiled.nodes[i].noise for i in compiled.ids("noise")]
        self.streams = [
            np.random.default_rng(s) for s in np.random.SeedSequence(seed).spawn(len(self.kinds))
        ]
        self.size = size
        self.noise = self.draw() if draw else ()
        self.discrete: tuple[Any, ...] = ()
        self.lags: list[int | None] = []
        self.history: list[list[Any]] = []
        self.first: tuple[Any, ...] = ()

    def draw(self) -> tuple[Any, ...]:
        return tuple(
            [
                stream.random(self.size) if kind == "uniform" else stream.standard_normal(self.size)
                for kind, stream in zip(self.kinds, self.streams, strict=True)
            ]
        )

    def draw_block(self, steps: int, runs: int) -> np.ndarray:
        """The same numbers as ``steps`` calls of :meth:`draw`, as ``(step, noise, run)``."""
        shape = (steps, runs)
        parts = [
            stream.random(shape) if kind == "uniform" else stream.standard_normal(shape)
            for kind, stream in zip(self.kinds, self.streams, strict=True)
        ]
        return np.stack(parts, axis=1) if parts else np.empty((steps, 0, runs))

    def start(self, first: tuple[Any, ...], delays: Sequence[Any], time: TimeSpec) -> None:
        self.first = self.discrete = first
        for delay in delays:
            if delay is None:
                self.lags.append(None)
                continue
            self.lags.append(int(_lag(delay, time)))
        self.history = [[] for _ in delays]

    def advance(self, inputs: tuple[Any, ...]) -> None:
        """Move to the next step given this step's inputs."""
        values = []
        for lag, past, value, first in zip(
            self.lags, self.history, inputs, self.first, strict=True
        ):
            if lag is None:
                values.append(value)
                continue
            past.append(value)
            step = len(past)
            values.append(past[step - lag] if step >= lag else first)
            if step >= lag:
                past[step - lag] = None  # release arrays that are no longer needed
        self.discrete = tuple(values)
        self.noise = self.draw() if self.kinds else ()

    @property
    def held(self) -> tuple[Any, ...]:
        return self.noise + self.discrete


def _integrate(
    compiled: CompiledModel,
    parameters: Mapping[str, Any],
    time: TimeSpec,
    seed: int,
    collect: Callable[[int, tuple[Any, ...], tuple[Any, ...]], None],
    progress: Progress | None,
) -> None:
    """Advance the model, passing every saved row to ``collect``."""
    program = compiled.program(vector=False)
    dt, start, steps, every = float(time.step), float(time.start), time.steps, time.save_every
    memory = _Memory(compiled, seed, None)
    stocks = [compiled.nodes[name] for name in compiled.ids("stock")]
    floors = [i for i, node in enumerate(stocks) if node.non_negative]
    shocked = [i for i, node in enumerate(stocks) if node.shock is not None]
    groups = [plan.create(time.start, time.stop, time.step) for plan in compiled.groups]
    streams = _group_streams(seed, len(groups))
    starts = [partial(_start, g, rng) for g, rng in zip(groups, streams, strict=True)]
    watch = bool(memory.lags or shocked or groups or compiled.ids("discrete"))
    root = math.sqrt(time.step)
    advance = make_stepper(time.method)
    report_every = max(1, steps // 100)
    t = start
    try:
        values = tuple(parameters[i] for i in compiled.ids("constant"))
        y, first, delays, others, fixed, rhs, observe = program.factory(
            values, memory.noise, start, float(time.stop), dt, starts
        )
        memory.start(first, delays, time)
        for n in range(steps + 1):
            t = start + n * dt
            th = t + 0.5 * dt
            held = memory.held + others
            inputs: tuple[Any, ...] = ()
            shocks: tuple[Any, ...] = ()
            reads: tuple[Any, ...] = ()
            if n % every == 0 or watch:
                row, inputs, shocks, reads = observe(t, th, y, held)
                if n % every == 0:
                    collect(n // every, row, fixed)
            if progress is not None and n % report_every == 0:
                progress(n / steps)
            if n == steps:
                break

            y = advance(lambda at, state, th=th, held=held: rhs(at, th, state, held), t, y, dt)  # type: ignore[misc]
            if floors or shocked:
                state = list(y)
                for i, shock in zip(shocked, shocks, strict=True):
                    state[i] = state[i] + root * shock
                for i in floors:
                    state[i] = max(state[i], 0.0)
                y = tuple(state)
            if memory.lags or memory.kinds:
                memory.advance(inputs)
            if groups:
                others = tuple(
                    v for g, given in zip(groups, reads, strict=True) for v in g.step(given, t)
                )
    except (ArithmeticError, ValueError) as error:
        raise _explain(error, program, float(t)) from error


def _start(group: Any, rng: np.random.Generator, values: tuple[float, ...]) -> tuple[float, ...]:
    return tuple(group.start(values, rng))


# A model is worth compiling when Python would need clearly longer than the compiler, which takes
# about 10 ms for a small model, plus a second to load Numba in a new process.
_PYTHON_SECONDS = 0.2e-6  # for one equation, measured
_NATIVE_SECONDS = 10e-9  # the same in machine code, with the cost of the loop
_THREAD_SECONDS = 0.5e-3  # work that pays for a thread
_GROUP_SECONDS = 100e-6  # for one step of a small group
# The loop of agents and processes was loaded or compiled in this process. Until then short runs use
# Python: compiling takes about 20 seconds, once per machine.
_groups_ready = False
_BLOCK_SECONDS = 0.15  # time between progress reports
_STAGES = {"euler": 1, "heun": 2, "rk4": 4, "rk45": 8, "stiff": 40}
_BLOCK_NUMBERS = 4_000_000  # random numbers kept in memory
_RUN_NUMBERS = 20_000_000  # the same for all threads that run agents or processes
_THREADS = int(os.environ.get("STOCKFLOW_THREADS", "0")) or min(8, os.cpu_count() or 1)


def _compile_pays(compiled: CompiledModel, time: TimeSpec) -> bool:
    if compiled.groups:
        # Both versions draw the same numbers, so the choice does not change the results.
        if compiled.has_native and compiled.native.groups is None:
            return False
        seconds = time.steps * len(compiled.groups) * _GROUP_SECONDS
        return seconds > (0.02 if _groups_ready else 2.0)
    if compiled.has_native:
        return not compiled.native.failed
    size = len(compiled.observed)
    stages = _STAGES[time.method]
    if time.method == "stiff":  # one evaluation per stock for each Jacobian, in several inner steps
        stages += 50 * len(compiled.ids("stock"))
    seconds = time.steps * stages * size * _PYTHON_SECONDS
    loading = 0.0 if "numba" in sys.modules else 1.0
    return seconds > 0.05 + loading + 0.002 * size


def _native(
    compiled: CompiledModel,
    parameters: Mapping[str, Any],
    time: TimeSpec,
    seed: int,
    size: int | None,
    chosen: Sequence[str],
    progress: Progress | None,
    futures: int | None = None,
) -> tuple[np.ndarray, tuple[Any, ...]] | None:
    """Saved values ``(times, chosen, runs)`` and the fixed values, computed by machine code.

    Returns None when a single run met an error: Python then repeats it and names the variable.
    With ``futures`` that many consecutive runs share a set of random numbers with the next ones.
    """
    from . import kernels

    program = compiled.native
    runs = 1 if size is None else size
    worlds = runs if futures is None else min(runs, futures)  # that differ in their noise
    memory = _Memory(compiled, seed, None if size is None else worlds, draw=False)
    number: Callable[[float], Any] = float if size is None else np.float64
    times = (number(time.start), number(time.stop), number(time.step))
    values = tuple(parameters[i] for i in compiled.ids("constant"))
    begin = compiled.program(vector=size is not None, start_only=True)
    zeros = memory.draw_block(1, worlds)
    copies = zeros[0][:, np.arange(runs) % worlds]
    first_noise = tuple(copies[:, 0].tolist() if size is None else copies)
    try:
        y0, d0, delays, _, fixed = begin.factory(values, first_noise, *times)
    except (ArithmeticError, ValueError) as error:
        raise _explain(error, begin, time.start) from error

    def rows(items: Sequence[Any]) -> np.ndarray:
        if not items:
            return np.empty((runs, 0))
        return np.stack([np.broadcast_to(np.asarray(i, dtype=float), runs) for i in items], axis=1)

    constants = np.broadcast_to(program.constants(values, fixed, *times), (runs, _width(compiled)))
    constants = np.array(constants, order="C")  # writable, or Numba compiles once more
    state, held = rows(y0), rows(d0)
    first = held.copy()
    # Samples have no lag, marked by -1. The lag of a delay may differ between runs.
    lags = rows([-1 if d is None else _lag(d, time) for d in delays]).astype(np.int64)
    lengths = np.maximum(lags.max(axis=0), 0)
    offsets = np.concatenate([[0], np.cumsum(lengths)[:-1]]).astype(np.int64)[: len(lengths)]
    history = np.zeros((runs, int(lengths.sum())))
    stocks = [compiled.nodes[i] for i in compiled.ids("stock")]
    floors = np.array([i for i, n in enumerate(stocks) if n.non_negative], dtype=np.int64)
    shocked = np.array([i for i, n in enumerate(stocks) if n.shock is not None], dtype=np.int64)
    place = {name: i for i, name in enumerate(compiled.observed)}
    count = len(compiled.observed)
    places = (np.zeros(count, dtype=np.int64), np.array([place[i] for i in chosen], dtype=np.int64))
    out = np.empty((time.steps // time.save_every + 1, len(chosen), runs))
    inner = np.full((runs, 1), np.inf)
    method = kernels.METHODS[time.method]
    pattern = compiled.pattern if time.method == "stiff" else no_pattern()

    noisy = len(memory.kinds)
    limit = max(1, _BLOCK_NUMBERS // max(1, noisy * worlds)) if noisy else time.steps + 1
    seconds = runs * time.steps * _STAGES[time.method] * count * _NATIVE_SECONDS
    threads = min(_THREADS, runs, max(1, int(seconds / _THREAD_SECONDS)))
    edges = np.linspace(0, runs, threads + 1).astype(int)
    block, done = min(limit, max(1, 20_000 // runs)), 0
    noise = zeros
    with ThreadPoolExecutor(threads) if threads > 1 else nullcontext() as pool:
        while True:
            stop = min(done + block, time.steps)
            if noisy:
                # The last step needs numbers too: it is observed, though not advanced.
                extra = 1 if stop == time.steps else 0
                need = stop - done + extra - (1 if done == 0 else 0)
                parts = [zeros] if done == 0 else []
                noise = np.concatenate([*parts, memory.draw_block(need, worlds)])
            clock = np.array([done, stop, time.steps, time.save_every], dtype=np.int64)

            def work(low: int, high: int, clock: np.ndarray = clock, noise: Any = noise) -> Any:
                return kernels.advance(
                    program.rhs, program.observe, method, clock, constants, state, held, first,
                    inner, lags, offsets, history, noise, floors, shocked, places, out,
                    size is None, np.array([low, high], dtype=np.int64), pattern,
                )  # fmt: skip

            began = monotonic()
            if pool is None:
                code, _ = work(0, runs)
                if code != kernels.OK and size is None:
                    program.failed = True
                    return None
            else:
                list(pool.map(work, edges[:-1].tolist(), edges[1:].tolist()))
            seconds = monotonic() - began
            done = stop
            if progress is not None:
                progress(done / time.steps)
            if done == time.steps:
                return out, fixed
            # Python's own cost of a block is small, so aim for regular reports.
            block = min(limit, max(1, int(block * min(20.0, _BLOCK_SECONDS / max(seconds, 1e-6)))))


class _Signals:
    """What compiled runs and the thread that waits for them tell each other."""

    def __init__(self, runs: int, threads: int) -> None:
        self.threads = threads
        self.table = np.zeros((runs, 2), dtype=np.int64)  # steps done, request to stop

    def watch(self, work: Callable[[int], None], steps: int, progress: Progress | None) -> None:
        """Do ``work`` for every run in threads, and report."""
        runs = len(self.table)
        if self.threads == 1 and progress is None:
            for run in range(runs):
                work(run)
            return
        with ThreadPoolExecutor(self.threads) as pool:
            pending = {pool.submit(work, run) for run in range(runs)}
            try:
                while pending:
                    done, pending = wait(pending, _BLOCK_SECONDS, FIRST_EXCEPTION)
                    for item in done:
                        item.result()
                    if progress is not None:
                        progress(float(self.table[:, 0].sum()) / (steps * runs))
            except BaseException:
                self.table[:, 1] = 1
                for item in pending:
                    item.cancel()
                raise


def _native_groups(
    compiled: CompiledModel,
    parameters: Sequence[Mapping[str, float]],
    time: TimeSpec,
    seeds: Sequence[int],
    chosen: Sequence[str],
    progress: Progress | None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Models with agents or processes as machine code, run by run.

    Returns saved values ``(times, chosen, runs)``, fixed values ``(fixed, runs)`` and a code for
    each run: 0 if it succeeded, :data:`_AGAIN` if Python must repeat it, else an error. None means
    that the model cannot be compiled. Every run gives the numbers of :func:`_integrate`.
    """
    global _groups_ready
    noisy = len(compiled.ids("noise"))
    if noisy * (time.steps + 1) > _RUN_NUMBERS:
        return None
    program = compiled.native
    code = program.groups
    if code is None:
        return None
    from . import hybrid_kernels, kernels
    from .hybrid_native import MAX_GROUPS

    times = (float(time.start), float(time.stop), float(time.step))
    begin = compiled.program(vector=False, start_only=True)
    arrays = code.arrays()
    stocks = [compiled.nodes[i] for i in compiled.ids("stock")]
    floors = np.array([i for i, n in enumerate(stocks) if n.non_negative], dtype=np.int64)
    shocked = np.array([i for i, n in enumerate(stocks) if n.shock is not None], dtype=np.int64)
    place = {name: i for i, name in enumerate(compiled.observed)}
    places = np.array([place[i] for i in chosen], dtype=np.int64)
    visible = np.array([place[i] for i in compiled.outputs if i in place], dtype=np.int64)
    widths = np.array([len(place), len(code.reads)], dtype=np.int64)
    clock = np.array([time.steps, time.save_every], dtype=np.int64)
    pattern = compiled.pattern if time.method == "stiff" else no_pattern()
    method = kernels.METHODS[time.method]
    runs = len(parameters)
    out = np.empty((time.steps // time.save_every + 1, len(chosen), runs))
    steady = np.empty((len(compiled.fixed), runs))
    codes = np.zeros(runs, dtype=np.int64)
    # Every thread keeps the random numbers of its run in memory.
    fitting = _RUN_NUMBERS // max(1, noisy * (time.steps + 1))
    signals = _Signals(runs, min(_THREADS, runs, fitting))

    def work(run: int) -> None:
        if signals.table[run, 1]:
            return
        seed = seeds[run]
        memory = _Memory(compiled, seed, None, draw=False)
        noise = memory.draw_block(time.steps + 1, 1)[:, :, 0]
        groups = [plan.create(time.start, time.stop, time.step) for plan in compiled.groups]
        streams = _group_streams(seed, len(groups))
        starts = [partial(_start, g, rng) for g, rng in zip(groups, streams, strict=True)]
        values = tuple(float(parameters[run][i]) for i in compiled.ids("constant"))
        try:
            y0, d0, delays, b0, fixed = begin.factory(
                values, tuple(noise[0].tolist()), *times, starts
            )
            lags = [-1 if d is None else int(_lag(d, time)) for d in delays]
        except (ArithmeticError, ValueError, SimulationError):
            codes[run] = hybrid_kernels.FAULT
            return
        lengths = np.maximum(np.array(lags, dtype=np.int64), 0)
        offsets = np.cumsum(lengths) - lengths
        state, held = np.array(y0, dtype=float), np.array(d0, dtype=float)
        table = np.empty(out.shape[:2])
        padded = (*streams, *[streams[0]] * (MAX_GROUPS - len(streams)))
        codes[run] = hybrid_kernels.simulate(
            program.rhs, program.observe, program.formula, method, clock,
            np.array([*values, *fixed, *times], dtype=float), state, held, held.copy(),
            np.array(lags, dtype=np.int64), offsets, np.zeros(int(lengths.sum())),
            np.ascontiguousarray(noise), floors, shocked, pattern, widths, places, visible,
            table, arrays, code.pack(groups), np.array(b0, dtype=float), padded,
            signals.table[run],
        )  # fmt: skip
        out[:, :, run], steady[:, run] = table, fixed
        signals.table[run, 0] = time.steps

    signals.watch(work, time.steps, progress)
    _groups_ready = True
    return out, steady, codes


_AGAIN = 3  # hybrid_kernels.REPEAT


def _group_streams(seed: int, count: int) -> list[np.random.Generator]:
    """Groups draw from streams of their own, so that adding one does not change other noise."""
    return [np.random.default_rng([seed, 1, k]) for k in range(count)]


def _width(compiled: CompiledModel) -> int:
    return len(compiled.ids("constant")) + len(compiled.fixed) + 3


def run(
    compiled: CompiledModel,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    name: str = "base",
    title: str = "",
    progress: Progress | None = None,
    include_hidden: bool = False,
) -> SimulationResult:
    """Simulate once. Raises :class:`SimulationError` if any value stops being finite."""
    time = time or compiled.model.time
    parameters = merge_constants(compiled, overrides)
    check_size(time, len(compiled.nodes))
    seed = compiled.model.seed if seed is None else seed
    changing, fixed_ids = compiled.observed, compiled.fixed
    count = time.steps // time.save_every + 1
    table: np.ndarray | None = None
    constants: tuple[Any, ...] = ()
    if compiled.groups and _compile_pays(compiled, time):
        hybrid = _native_groups(compiled, [parameters], time, [seed], changing, progress)
        if hybrid is not None and hybrid[2][0] == 0:
            table, constants = hybrid[0][:, :, 0], tuple(hybrid[1][:, 0].tolist())
    elif _compile_pays(compiled, time):
        found = _native(compiled, parameters, time, seed, None, changing, progress)
        if found is not None and np.isfinite(found[0]).all():
            table, constants = found[0][:, :, 0], found[1]
    if table is None:
        rows: list[tuple[Any, ...]] = []

        def collect(index: int, row: tuple[Any, ...], fixed: tuple[Any, ...]) -> None:
            nonlocal constants
            rows.append(row)
            constants = fixed

        _integrate(compiled, parameters, time, seed, collect, progress)
        table = np.array(rows, dtype=float).reshape(count, len(changing))

    times = time.saved_times
    index = pd.Index(times, name="time")
    frame = pd.DataFrame(table, columns=changing, index=index)
    if fixed_ids:
        steady = pd.DataFrame(
            np.tile(np.array(constants, dtype=float), (count, 1)),
            columns=fixed_ids,
            index=frame.index,
        )
        frame = pd.concat([frame, steady], axis=1)
    if not include_hidden:
        frame = frame[compiled.outputs]
    broken = ~np.isfinite(frame.to_numpy())
    if broken.any():
        row_index = int(broken.any(axis=1).argmax())
        column = frame.columns[int(broken[row_index].argmax())]
        raise SimulationError(
            f"'{column}' is no longer a finite number at time {times[row_index]:g}. "
            "Check the equations or use a smaller step"
        )
    return SimulationResult(name, title or name, frame, parameters, time)


def run_scenarios(
    compiled: CompiledModel,
    names: Iterable[str] | None = None,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
) -> list[SimulationResult]:
    """Run named scenarios (default: base and all defined), plus ``custom`` for overrides."""
    scenarios = compiled.model.scenarios
    chosen = list(dict.fromkeys(["base", *scenarios] if names is None else names))
    plans: list[tuple[str, str, dict[str, float]]] = []
    for name in chosen:
        if name == "base":
            plans.append(("base", "Base", {}))
        elif name in scenarios:
            plans.append((name, scenarios[name].title or name, scenarios[name].set))
        else:
            raise ModelError([Issue("scenarios", f"unknown scenario '{name}'")])
    if overrides:
        plans.append(("custom", "Custom", dict(overrides)))
    if not plans:
        raise ModelError([Issue("scenarios", "choose at least one scenario")])
    check_size(time or compiled.model.time, len(compiled.nodes) * len(plans))
    results = []
    for index, (name, title, values) in enumerate(plans):

        def part(fraction: float, index: int = index) -> None:
            if progress is not None:
                progress((index + fraction) / len(plans))

        results.append(
            run(compiled, values, time=time, seed=seed, name=name, title=title, progress=part)
        )
    return results


_STUDIES = (
    "scenarios", "sensitivity", "optimization", "calibration", "policies", "tests",
    "forecasts", "discovery", "information", "dashboards",
)  # fmt: skip


def with_decisions(
    compiled: CompiledModel,
    decisions: Mapping[str, Sequence[Sequence[float]]],
    overrides: Mapping[str, float] | None = None,
) -> CompiledModel:
    """A copy of the model in which some constants change at given moments: ``[time, value]`` pairs.

    Such a constant becomes a sum of steps, so its value is constant within every time step.
    ``overrides`` gives the values before the first moment. Pass those of other constants to
    :func:`run`, because the copy does not contain them.
    """
    model = compiled.model
    values = merge_constants(compiled, overrides)
    issues = []
    constants, auxiliaries = dict(model.constants), dict(model.auxiliaries)
    for name, changes in decisions.items():
        path = f"decisions.{name}"
        if name not in constants or constants[name].dims:
            issues.append(Issue(path, f"'{name}' is not a constant without dimensions"))
            continue
        times = [t for t, _ in changes]
        if not all(math.isfinite(x) for pair in changes for x in pair) or times != sorted(times):
            issues.append(Issue(path, "give finite numbers in order of time"))
            continue
        item = constants.pop(name)
        now, equation = values[name], repr(values[name])
        for moment, value in changes:
            equation += f" + step({float(value) - now!r}, {float(moment)!r})"
            now = float(value)
        auxiliaries[name] = Variable(
            equation=equation, label=item.label, unit=item.unit, doc=item.doc
        )
    if issues:
        raise ModelError(issues)
    kept: dict[str, Any] = {"constants": constants, "auxiliaries": auxiliaries}
    # Definitions that vary a constant would be refused now, and are not needed to run.
    for section in _STUDIES:
        kept[section] = {}
    return compile_model(model.model_copy(update=kept))


def warm_up() -> None:
    """Load the compiled time loop, so that the first run of a process does not wait for it."""
    model = Model.model_validate({"name": "x", "stocks": {"x": {"net_flow": "1"}}})
    compiled = compile_model(model)
    _native(compiled, {}, model.time, 1, None, ["x"], None)
    # The loop of agents and processes is the same function for all models, too.
    group = {"arrivals": "1", "stages": [{"name": "s", "duration": "1"}]}
    hybrid = compile_model(Model.model_validate({"name": "x", "processes": {"p": group}}))
    _native_groups(hybrid, [{}], hybrid.model.time, [1], [], None)


def run_batch(
    compiled: CompiledModel,
    samples: Mapping[str, np.ndarray],
    outputs: Sequence[str],
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
    futures: int | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Simulate many parameter sets at once.

    Returns the saved times and an array shaped ``(times, outputs, runs)``. Runs that fail
    numerically contain NaN or infinity instead of raising.

    Every run has random numbers of its own. In a model with agents or processes, run ``i`` is what
    :func:`run` gives with ``seed + i``. In other models the numbers of a run depend on ``seed`` and
    on the size of the batch. With ``futures``, run ``i`` meets the random numbers of run
    ``i % futures``, as if every ``futures`` consecutive runs were a batch, so that parameter sets
    can be compared without differences in luck. The number of threads never matters.
    """
    time = time or compiled.model.time
    size = len(next(iter(samples.values())))
    merge_constants(compiled, {k: float(v[0]) for k, v in samples.items()})
    parameters: dict[str, Any] = {k: np.float64(v) for k, v in compiled.constants.items()}
    parameters.update({k: np.asarray(v, dtype=float) for k, v in samples.items()})

    changing, fixed_ids = compiled.observed, compiled.fixed
    seed = compiled.model.seed if seed is None else seed
    count = time.steps // time.save_every + 1
    times = time.saved_times
    values = np.empty((count, len(outputs), size))
    if compiled.groups:
        _hybrid_batch(compiled, samples, outputs, time, seed, progress, futures or size, values)
        return times, values
    moving = [o for o in outputs if o in changing]
    with np.errstate(all="ignore"):
        found = _native(compiled, parameters, time, seed, size, moving, progress, futures)
    assert found is not None
    table, fixed = found
    for column, name in enumerate(outputs):
        if name in changing:
            values[:, column] = table[:, moving.index(name)]
        else:
            values[:, column] = fixed[fixed_ids.index(name)]
    return times, values


def _hybrid_batch(
    compiled: CompiledModel,
    samples: Mapping[str, np.ndarray],
    outputs: Sequence[str],
    time: TimeSpec,
    seed: int,
    progress: Progress | None,
    futures: int,
    values: np.ndarray,
) -> None:
    """Agents and processes are simulated run by run, each run with random numbers of its own."""
    size = values.shape[2]
    constants = compiled.constants
    parameters = [
        constants | {k: float(v[index]) for k, v in samples.items()} for index in range(size)
    ]
    seeds = [seed + index % futures for index in range(size)]
    moving = [o for o in outputs if o in set(compiled.observed)]
    found = None
    if _groups_ready or size * time.steps * len(compiled.groups) * _GROUP_SECONDS > 2:
        found = _native_groups(compiled, parameters, time, seeds, moving, progress)
    again = list(range(size))
    if found is not None:
        table, steady, codes = found
        fixed = compiled.fixed
        for column, name in enumerate(outputs):
            values[:, column] = (
                table[:, moving.index(name)] if name in moving else steady[fixed.index(name)]
            )
        broken = (codes != 0) | ~np.isfinite(steady).all(axis=0)
        values[:, :, broken] = np.nan
        again = np.flatnonzero(codes == _AGAIN).tolist()
        progress = None  # everything was reported

    for number, index in enumerate(again):

        def part(fraction: float, number: int = number) -> None:
            if progress is not None:
                progress((number + fraction) / len(again))

        values[:, :, index] = _python_run(
            compiled, parameters[index], outputs, time, seeds[index], part
        )


def _python_run(
    compiled: CompiledModel,
    parameters: Mapping[str, float],
    outputs: Sequence[str],
    time: TimeSpec,
    seed: int,
    progress: Progress,
) -> np.ndarray:
    """One run of a batch by the Python version. A failed run is NaN."""
    rows: list[tuple[Any, ...]] = []
    constants: tuple[Any, ...] = ()

    def collect(_: int, row: tuple[Any, ...], fixed: tuple[Any, ...]) -> None:
        nonlocal constants
        rows.append(row)
        constants = fixed

    failed = np.full((time.steps // time.save_every + 1, len(outputs)), np.nan)
    try:
        _integrate(compiled, parameters, time, seed, collect, progress)
    except SimulationError:
        return failed
    names = [*compiled.observed, *compiled.fixed]
    table = np.array([(*row, *constants) for row in rows], dtype=float)
    table = table[:, [names.index(name) for name in compiled.outputs]]
    if not np.isfinite(table).all():
        return failed
    found: np.ndarray = table[:, [compiled.outputs.index(name) for name in outputs]]
    return found
