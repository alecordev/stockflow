"""Execution of a run with the store mocked and, where numbers do not matter, the engine too."""

import sqlite3
import threading
import time
from unittest.mock import create_autospec

import pytest

from stockflow.compiler import compile_model
from stockflow.errors import ModelError, StockflowError
from stockflow.loader import loads
from stockflow.results import RunOutput
from stockflow_jobs import Store, execution

SOURCE = """\
name: tank
time: {stop: 10, step: 1}
constants: {rate: 0.1, full: 10}
stocks: {water: {initial: full, outflows: [draining]}}
flows: {draining: rate * water}
scenarios: {leak: {set: {rate: 0.5}}, half: {set: {full: 5}}}
sensitivity: {spread: {runs: 5, parameters: {rate: {min: 0, max: 1}}}}
optimization:
  most: {goal: maximize, variable: water, parameters: {rate: [0, 1]}, max_evaluations: 20}
data: {seen: {times: [0, 5, 10], values: [10, 6, 4]}}
calibration:
  rate:
    observations: [{variable: water, data: seen}]
    parameters: {rate: {min: 0, max: 1}}
    samples: 200
policies:
  both:
    objectives:
      - {variable: water, goal: maximize}
      - {variable: draining, goal: maximize, reduce: mean}
    parameters: {rate: [0, 1]}
    population: 8
    generations: 2
forecasts: {ahead: {calibration: rate, cutoffs: [5], horizon: 5}}
discovery:
  empty:
    outcome: {variable: water, max: 2}
    parameters: {rate: {min: 0, max: 0.5}}
    runs: 200
information:
  measure:
    options: [base, half]
    objective: {variable: water, goal: maximize}
    uncertain: {rate: {min: 0, max: 0.5}}
    runs: 200
tests: {positive: water >= 0}
"""


@pytest.fixture
def store(monkeypatch, tmp_path):
    mock = create_autospec(Store, instance=True)
    mock.run_folder.return_value = tmp_path / "result"
    mock.run.return_value = {"source": SOURCE, "format": "yaml", "request": {"kind": "simulate"}}
    monkeypatch.setattr(execution, "Store", lambda folder: mock)
    return mock


def outcome(store):
    ((_, status, *rest), _) = store.finish_run.call_args
    return status, rest[-1]


@pytest.mark.parametrize(
    ("request_", "table"),
    [
        ({"kind": "simulate", "scenarios": ["base", "leak"]}, "series"),
        ({"kind": "sensitivity", "sensitivity": "spread"}, "bands"),
        ({"kind": "optimize", "optimization": "most"}, "history"),
        ({"kind": "calibrate", "calibration": "rate"}, "samples"),
        ({"kind": "policy", "policy": "both"}, "front"),
        ({"kind": "test"}, "tests"),
    ],
)
def test_every_kind_is_computed_and_saved(store, tmp_path, request_, table):
    store.run.return_value["request"] = request_
    execution.execute("r", "data", 60)
    assert outcome(store)[0] == "succeeded"
    assert table in RunOutput.load(tmp_path / "result").tables


@pytest.mark.parametrize(
    "request_",
    [
        {"kind": "forecast", "forecast": "ahead"},
        {"kind": "discover", "discovery": "empty"},
        {"kind": "information", "information": "measure"},
    ],
)
def test_studies_are_computed_and_saved(store, tmp_path, request_):
    store.run.return_value["request"] = request_
    execution.execute("r", "data", 60)
    assert outcome(store) == ("succeeded", "Finished")
    output = RunOutput.load(tmp_path / "result")
    assert output.kind == request_["kind"]
    assert len(output.main_table)


def _information(**change):
    spec = {
        "options": ["base", "half"],
        "objective": {"variable": "water", "goal": "maximize"},
        "uncertain": {"rate": {"min": 0, "max": 1}},
    }
    return {"kind": "information", "information": {**spec, **change}}


def _forecast(**change):
    return {
        "kind": "forecast",
        "forecast": {"calibration": "rate", "cutoffs": [5], "horizon": 5, **change},
    }


@pytest.mark.parametrize(
    ("request_", "path"),
    [
        (_forecast(calibration="nope"), "forecast"),
        (_forecast(cutoffs=["2024-01-05"]), "forecast.cutoffs"),
        (_information(options=["base", "nope"]), "information.options"),
        (_information(options=["base", "leak"]), "information.options"),
        (_information(uncertain={"x": {"min": 0, "max": 1}}), "information"),
    ],
)
def test_studies_that_do_not_fit_the_model(request_, path):
    with pytest.raises(ModelError) as caught:
        execution.resolve(compile_model(loads(SOURCE)), request_)
    assert caught.value.issues[0].path == path


def test_dates_of_a_forecast_become_times():
    source = SOURCE.replace("step: 1}", "step: 1, unit: day, origin: 2024-01-01}", 1)
    _, spec = execution.resolve(compile_model(loads(source)), _forecast(cutoffs=["2024-01-06"]))
    assert spec.cutoffs == [5]


def test_a_run_that_cannot_be_claimed_is_left_alone(store):
    store.start_run.return_value = False
    execution.execute("r", "data", 60)
    store.run.assert_not_called()
    store.finish_run.assert_not_called()


def test_cancellation_before_saving(store, tmp_path):
    store.report.return_value = False
    execution.execute("r", "data", 60)
    assert outcome(store)[0] == "cancelled"
    assert not (tmp_path / "result").exists()


def test_results_of_a_deleted_run_are_removed(store, tmp_path):
    store.finish_run.return_value = False
    execution.execute("r", "data", 60)
    assert not (tmp_path / "result").exists()


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (StockflowError("division by zero"), "division by zero"),
        (MemoryError(), "the run needs more memory than available"),
        (RuntimeError("secret detail"), "internal error; see the server log"),
    ],
)
def test_errors_become_messages(store, monkeypatch, error, message):
    def fail(row, progress):
        raise error

    monkeypatch.setattr(execution, "_compute", fail)
    execution.execute("r", "data", 60)
    assert outcome(store) == ("failed", message)


def test_the_time_limit_stops_a_run(store, monkeypatch):
    monkeypatch.setattr(execution, "_compute", lambda row, progress: progress(0.5))
    execution.execute("r", "data", -1)
    status, message = outcome(store)
    assert status == "failed"
    assert "limit" in message


def test_the_worker_shows_that_it_is_alive(store, monkeypatch):
    def slow(row, progress):
        deadline = time.monotonic() + 5
        while store.beat.call_count < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        raise StockflowError("done")

    store.beat.side_effect = [OSError("busy"), None, None, *[None] * 1000]
    monkeypatch.setattr(execution, "HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(execution, "_compute", slow)
    execution.execute("r", "data", 60)
    assert store.beat.call_count >= 3, "one failed beat must not end the heartbeat"


@pytest.mark.parametrize(
    ("request_", "path"),
    [
        ({"kind": "simulate", "scenarios": ["nope"]}, "scenarios"),
        ({"kind": "sensitivity"}, "sensitivity"),
        ({"kind": "optimize", "optimization": "nope"}, "optimization"),
        ({"kind": "calibrate"}, "calibration"),
        ({"kind": "policy", "policy": {"objectives": [], "parameters": {}}}, "policy.objectives"),
        (
            {
                "kind": "calibrate",
                "calibration": {
                    "observations": [{"variable": "water", "data": "nope"}],
                    "parameters": {"rate": {"min": 0, "max": 1}},
                },
            },
            "calibration.data",
        ),
        (
            {"kind": "sensitivity", "sensitivity": {"parameters": {"x": {"min": 0, "max": 1}}}},
            "sensitivity",
        ),
    ],
)
def test_resolve_names_what_does_not_fit_the_model(request_, path):
    with pytest.raises(ModelError) as caught:
        execution.resolve(compile_model(loads(SOURCE)), request_)
    assert caught.value.issues[0].path == path


def test_resolve_finds_named_definitions():
    compiled = compile_model(loads(SOURCE))
    time_spec, spec = execution.resolve(
        compiled, {"kind": "sensitivity", "sensitivity": "spread", "time": {"stop": 5}}
    )
    assert time_spec.stop == 5
    assert spec.runs == 5


def test_decisions_keep_the_overrides_of_other_constants(store):
    source = (
        "name: tank\ntime: {stop: 4, step: 1}\nconstants: {inflow: 1, leak: 0}\n"
        "stocks: {water: {initial: 0, net_flow: inflow - leak}}\n"
    )
    request = {
        "kind": "simulate",
        "decisions": {"inflow": [[2, 5]]},
        "overrides": {"inflow": 3, "leak": 1},
    }
    row = {"source": source, "format": "yaml", "request": request}
    output = execution._compute(row, lambda fraction: None)
    # Two steps of 3 - 1, then two of 5 - 1.
    assert output.tables["series"]["water"].tolist() == [0, 2, 4, 8, 12]


@pytest.mark.parametrize("change", [{"kind": "test"}, {"scenarios": ["leak"]}])
def test_decisions_belong_to_one_simulation(change):
    model = compile_model(loads(SOURCE, "yaml"))
    request = {"kind": "simulate", "decisions": {"rate": [[1, 0]]}, **change}
    with pytest.raises(ModelError, match="decisions need a simulation"):
        execution.resolve(model, request)


@pytest.fixture
def ended(monkeypatch):
    """Exit codes, instead of the end of the test process."""
    codes = []

    def leave(code):
        codes.append(code)
        raise SystemExit  # ends the thread

    monkeypatch.setattr(execution.os, "_exit", leave)
    monkeypatch.setattr(execution, "_disposable", threading.Event())
    return codes


@pytest.mark.parametrize("disposable", [True, False])
def test_a_run_that_does_not_react_ends_its_pool_process_only(
    store, monkeypatch, ended, disposable
):
    monkeypatch.setattr(execution, "HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(execution, "UNRESPONSIVE_SECONDS", 0)
    monkeypatch.setattr(execution, "_compute", lambda row, progress: time.sleep(0.3))
    if disposable:
        execution._disposable.set()
    store.report.return_value = False
    execution.execute("r", "data", 0.05)
    assert ended == ([1] if disposable else [])
    messages = [call.args[-1] for call in store.finish_run.call_args_list]
    assert any("without a response" in str(m) for m in messages) == disposable


def test_a_forked_process_ends_when_it_is_adopted(monkeypatch, ended):
    """Celery's processes: multiprocessing knows no parent, so the system is asked."""
    parents = iter([7, 7, 7, 1])
    monkeypatch.setattr(execution.os, "getppid", lambda: next(parents, 1))
    monkeypatch.setattr(execution, "_PARENT_SECONDS", 0.001)
    monkeypatch.setattr(execution.multiprocessing, "parent_process", lambda: None)
    execution.join_pool()
    deadline = time.monotonic() + 5
    while not ended and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ended == [1]
    assert execution._disposable.is_set()


def test_a_busy_database_does_not_cost_a_run_its_result(store, monkeypatch):
    busy = sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(execution, "_REPORT_SECONDS", 0)
    store.report.side_effect = busy
    store.finish_run.side_effect = [busy, busy, True]
    execution.execute("r", "data", 60)
    assert store.report.call_args.args[2] == "Saving results"
    assert store.finish_run.call_count == 3
    assert outcome(store) == ("succeeded", "Finished")
