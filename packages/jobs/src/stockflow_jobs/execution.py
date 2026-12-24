"""Execution of one run in a worker process. Nothing here imports FastAPI."""

from __future__ import annotations

import logging
import multiprocessing
import os
import shutil
import signal
import sqlite3
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from functools import partial
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from stockflow.analysis import run_optimization, run_sensitivity
from stockflow.compiler import CompiledModel, compile_model
from stockflow.dates import parse_date, to_time
from stockflow.decisions import run_calibration, run_policy, run_tests
from stockflow.discovery import run_discovery
from stockflow.errors import Cancelled, Issue, ModelError, StockflowError
from stockflow.forecast import run_forecast
from stockflow.information import run_information
from stockflow.loader import issue_path, loads
from stockflow.results import (
    RunOutput,
    from_calibration,
    from_discovery,
    from_forecast,
    from_information,
    from_optimization,
    from_policy,
    from_sensitivity,
    from_simulations,
    from_tests,
)
from stockflow.schema import (
    CalibrationSpec,
    DiscoverySpec,
    ForecastSpec,
    InformationSpec,
    OptimizationSpec,
    PolicySpec,
    SensitivitySpec,
    TimeSpec,
)
from stockflow.simulate import merge_constants, override_time, run_scenarios, with_decisions
from stockflow.simulate import warm_up as load_time_loop

from .queue import HARD_LIMIT_MARGIN
from .store import Store

log = logging.getLogger(__name__)
_REPORT_SECONDS = 0.15
_FINISH_TRIALS = 4
HEARTBEAT_SECONDS = 10
#: A run checks its time limit whenever it reports progress. One that does not react ends with its
#: process after this time, before Celery ends it without a reason.
UNRESPONSIVE_SECONDS = HARD_LIMIT_MARGIN / 2
_PARENT_SECONDS = 1.0
_disposable = threading.Event()  # this process belongs to a pool, which replaces it
#: Kinds with a definition: where a request and a model have it, and its schema.
_SPECS: dict[str, tuple[str, str, Any]] = {
    "sensitivity": ("sensitivity", "sensitivity", SensitivitySpec),
    "optimize": ("optimization", "optimization", OptimizationSpec),
    "calibrate": ("calibration", "calibration", CalibrationSpec),
    "policy": ("policy", "policies", PolicySpec),
    "forecast": ("forecast", "forecasts", ForecastSpec),
    "discover": ("discovery", "discovery", DiscoverySpec),
    "information": ("information", "information", InformationSpec),
}


class _TimedOut(StockflowError):
    pass


def warm_up() -> None:
    """Pool initializer: the parent handles the keyboard, and imports above are already paid for."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if sys.platform == "win32":  # Ctrl+Break
        signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    join_pool()


def join_pool() -> None:
    """Every process of a pool calls this first: it then never outlives its parent.

    A pool ends its processes only in an orderly shutdown; if the parent is killed, they would
    wait for work forever and keep their memory. The run is lost anyway: a new parent fails it.
    """
    _disposable.set()
    parent = multiprocessing.parent_process()
    # Celery forks its processes with a library of its own, which multiprocessing does not know.
    wait = parent.join if parent is not None else partial(_adopted, os.getppid())

    def watch() -> None:
        wait()
        os._exit(1)

    threading.Thread(target=watch, name="parent-watch", daemon=True).start()


def _adopted(parent: int) -> None:
    """Return when the parent is gone: the system then gives its children to another process."""
    while os.getppid() == parent:
        time.sleep(_PARENT_SECONDS)


def warm_up_in_background() -> None:
    """Load the compiled time loop without delaying the caller; runs may start meanwhile."""
    threading.Thread(target=load_time_loop, name="warm-up", daemon=True).start()


def ready() -> None:
    """Load the compiled time loop; submitting this also makes the pool start a process."""
    load_time_loop()


def decided(
    compiled: CompiledModel, decisions: dict[str, Any] | None, overrides: dict[str, float] | None
) -> tuple[CompiledModel, dict[str, float]]:
    """The model with its decisions, and the overrides that are left for the other constants."""
    overrides = overrides or {}
    if not decisions:
        return compiled, overrides
    rest = {name: value for name, value in overrides.items() if name not in decisions}
    return with_decisions(compiled, decisions, overrides), rest


def resolve(compiled: CompiledModel, request: dict[str, Any]) -> tuple[TimeSpec, Any]:
    """Check a request against its model. Raises :class:`ModelError` with every location."""
    model = compiled.model
    time_spec = override_time(model.time, request.get("time"))
    merge_constants(compiled, request.get("overrides"))
    if decisions := request.get("decisions"):
        if request["kind"] != "simulate" or set(request.get("scenarios") or []) - {"base"}:
            message = "decisions need a simulation without other scenarios"
            raise ModelError([Issue("decisions", message)])
        decided(compiled, decisions, request.get("overrides"))
    if request["kind"] == "simulate":
        unknown = set(request.get("scenarios") or []) - {"base", *model.scenarios}
        if unknown:
            names = ", ".join(sorted(unknown))
            raise ModelError([Issue("scenarios", f"unknown scenario: {names}")])
        return time_spec, None
    if request["kind"] == "test":
        return time_spec, None
    key, section, schema = _SPECS[request["kind"]]
    defined: dict[str, Any] = getattr(model, section)
    given = request.get(key)
    if given is None or isinstance(given, str):
        if given not in defined:
            raise ModelError([Issue(key, f"name a definition of the model or give one: {given}")])
        return time_spec, defined[given]
    try:
        spec = schema.model_validate(given)
    except ValidationError as error:
        raise ModelError(
            [
                Issue(issue_path([key, *e["loc"]]), e["msg"].removeprefix("Value error, "))
                for e in error.errors()
            ]
        ) from error
    if isinstance(spec, ForecastSpec):
        spec = _without_dates(spec, time_spec)
    _check_spec(compiled, key, spec)
    return time_spec, spec


def _without_dates(spec: ForecastSpec, time: TimeSpec) -> ForecastSpec:
    """The compiler does this for the definitions of a model."""
    if not any(isinstance(c, str) for c in spec.cutoffs):
        return spec
    if time.origin is None:
        message = "dates need time.origin, the date at time 0"
        raise ModelError([Issue("forecast.cutoffs", message)])
    cutoffs = [
        to_time(parse_date(c), time.origin, time.unit) if isinstance(c, str) else c
        for c in spec.cutoffs
    ]
    return spec.model_copy(update={"cutoffs": cutoffs})


def _check_spec(compiled: CompiledModel, key: str, spec: Any) -> None:
    """References of a definition that came with the request; the compiler checks the others."""
    variables: list[str] = []
    series: list[str] = []
    constants = set(getattr(spec, "parameters", ()))
    issues: list[Issue] = []
    match spec:
        case SensitivitySpec():
            compiled.resolve_outputs(spec.outputs)
        case OptimizationSpec():
            variables = [spec.variable]
            series = [spec.data] if spec.data is not None else []
        case CalibrationSpec():
            variables = [o.variable for o in spec.observations]
            series = [o.data for o in spec.observations]
        case PolicySpec():
            variables = [o.variable for o in spec.objectives]
            variables += [c.variable for c in spec.constraints]
            constants |= set(spec.uncertain)
        case ForecastSpec():
            if spec.calibration not in compiled.model.calibration:
                issues.append(Issue(key, f"unknown calibration '{spec.calibration}'"))
        case DiscoverySpec():
            variables = [spec.outcome.variable]
            constants |= set(spec.set)
        case InformationSpec():
            variables = [spec.objective.variable]
            constants |= set(spec.uncertain)
            issues += _check_options(compiled, spec)
    issues += [
        Issue(key, f"not a single simulated variable: '{name}'")
        for name in variables
        if name not in compiled.outputs or name in compiled.model.data
    ]
    issues += [
        Issue(f"{key}.data", f"unknown data '{name}'")
        for name in series
        if name not in compiled.model.data
    ]
    if unknown := constants - compiled.constants.keys():
        issues.append(Issue(key, f"not a constant: {', '.join(sorted(unknown))}"))
    if issues:
        raise ModelError(issues)


def _check_options(compiled: CompiledModel, spec: InformationSpec) -> list[Issue]:
    issues = []
    for option in spec.options:
        scenario = compiled.model.scenarios.get(option)
        if option != "base" and scenario is None:
            issues.append(Issue("information.options", f"unknown scenario '{option}'"))
        elif scenario and (shared := scenario.set.keys() & spec.uncertain.keys()):
            message = f"'{option}' fixes the uncertain {', '.join(sorted(shared))}"
            issues.append(Issue("information.options", message))
    return issues


@contextmanager
def _heartbeat(store: Store, run_id: str, timeout: float) -> Iterator[None]:
    """Report life from a thread, because compiling, drawing and saving do not report progress."""
    stop = threading.Event()
    end = time.monotonic() + timeout + UNRESPONSIVE_SECONDS

    def beat() -> None:
        while not stop.wait(HEARTBEAT_SECONDS):
            try:
                store.beat(run_id)
            except Exception:  # a busy database; the next beat follows soon
                log.warning("no heartbeat for run %s", run_id, exc_info=True)
            if _disposable.is_set() and time.monotonic() > end:
                log.error("run %s ignored its time limit: its process ends", run_id)
                with suppress(Exception):
                    message = f"stopped after the limit of {timeout:g} seconds without a response"
                    store.finish_run(run_id, "failed", "Failed", message)
                os._exit(1)

    thread = threading.Thread(target=beat, name=f"heartbeat-{run_id}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def execute(run_id: str, data_dir: str, timeout: float) -> None:
    """Run one job from the store and record its outcome."""
    store = Store(Path(data_dir))
    if store.start_run(run_id):
        with _heartbeat(store, run_id, timeout):
            _execute(store, run_id, timeout)


def _finish(store: Store, run_id: str, *outcome: str) -> bool:
    """A busy database must not cost a finished run its result."""
    for _ in range(_FINISH_TRIALS - 1):
        try:
            return store.finish_run(run_id, *outcome)
        except sqlite3.OperationalError:
            log.warning("the end of run %s is stored again", run_id, exc_info=True)
            time.sleep(_REPORT_SECONDS)
    return store.finish_run(run_id, *outcome)


def _execute(store: Store, run_id: str, timeout: float) -> None:
    began = last = time.monotonic()

    def report(fraction: float, message: str) -> None:
        try:
            wanted = store.report(run_id, fraction, message)
        except sqlite3.OperationalError:  # a busy database; the next report follows soon
            log.warning("no progress stored for run %s", run_id, exc_info=True)
            return
        if not wanted:
            raise Cancelled

    def progress(fraction: float) -> None:
        nonlocal last
        moment = time.monotonic()
        if moment - began > timeout:
            raise _TimedOut(f"stopped after the limit of {timeout:g} seconds")
        if moment - last >= _REPORT_SECONDS:
            last = moment
            report(min(fraction, 1) * 0.98, "Running")

    folder = store.run_folder(run_id)
    try:
        row = store.run(run_id)
        if row is None:
            return
        output = _compute(row, progress)
        report(0.99, "Saving results")
        output.save(folder)
        finished = _finish(store, run_id, "succeeded", "Finished")
        if not finished:  # deleted while saving
            shutil.rmtree(folder, ignore_errors=True)
    except Cancelled:
        _finish(store, run_id, "cancelled", "Cancelled")
    except StockflowError as error:
        _finish(store, run_id, "failed", "Failed", str(error))
    except MemoryError:
        _finish(store, run_id, "failed", "Failed", "the run needs more memory than available")
    except Exception:
        log.exception("run %s failed unexpectedly", run_id)
        _finish(store, run_id, "failed", "Failed", "internal error; see the server log")


def _compute(row: dict[str, Any], progress: Any) -> RunOutput:
    compiled = compile_model(loads(row["source"], row["format"]))
    request = row["request"]
    time_spec, spec = resolve(compiled, request)
    options: dict[str, Any] = {
        "time": time_spec,
        "seed": request.get("seed"),
        "progress": progress,
    }
    overrides = request.get("overrides") or None
    if request["kind"] == "simulate":
        names = request.get("scenarios") or ["base"]
        if request.get("decisions"):
            compiled, overrides = decided(compiled, request["decisions"], overrides)
            names = [] if overrides else ["base"]
        return from_simulations(compiled, run_scenarios(compiled, names, overrides, **options))
    if request["kind"] == "test":
        return from_tests(compiled, run_tests(compiled, overrides, **options))
    if request["kind"] == "sensitivity":
        return from_sensitivity(compiled, run_sensitivity(compiled, spec, overrides, **options))
    if request["kind"] == "calibrate":
        return from_calibration(compiled, run_calibration(compiled, spec, overrides, **options))
    if request["kind"] == "policy":
        return from_policy(compiled, run_policy(compiled, spec, overrides, **options))
    if request["kind"] == "forecast":
        return from_forecast(compiled, run_forecast(compiled, spec, overrides, **options))
    if request["kind"] == "discover":
        return from_discovery(compiled, run_discovery(compiled, spec, overrides, **options))
    if request["kind"] == "information":
        return from_information(compiled, run_information(compiled, spec, overrides, **options))
    return from_optimization(compiled, run_optimization(compiled, spec, overrides, **options))
