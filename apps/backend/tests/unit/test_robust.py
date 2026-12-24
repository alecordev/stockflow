"""Races, overload and unusual input: each case once gave a wrong answer or none."""

import json
import threading
import time
from pathlib import Path
from unittest.mock import create_autospec

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from stockflow import dominance
from stockflow.results import RunOutput
from stockflow_api import dependencies, main
from stockflow_api.limits import CLOSING, LIVE, SLOW, Turns
from stockflow_api.routes import models
from stockflow_api.routes import results as result_routes
from stockflow_api.settings import Settings
from stockflow_jobs.store import Missing

from .conftest import MODEL, RUN, SOURCE, STAMP

STORY = {"title": "T", "blocks": [{"kind": "diagram", "run_id": "r"}]}


def test_a_model_deleted_while_a_run_starts(client, store, jobs):
    store.run.side_effect = lambda run_id: None
    assert client.post("runs", json={"model_id": "m"}).status_code == 404
    store.add_run.side_effect = Missing("m")
    jobs.submit.reset_mock()
    assert client.post("runs", json={"model_id": "m"}).status_code == 404
    jobs.submit.assert_not_called()


def test_a_run_deleted_while_it_is_cancelled(client, store):
    store.run.side_effect = [{**RUN, "status": "running"}, None]
    assert client.post("runs/r/cancel").status_code == 404


def test_a_story_deleted_while_it_is_changed(client, store, results):
    store.story.return_value = {
        "id": "s", "title": "T", "description": "", "blocks": [], "created_at": STAMP,
        "updated_at": STAMP,
    }  # fmt: skip
    store.save_story.return_value = False
    assert client.put("stories/s", json=STORY).status_code == 404
    assert store.save_story.call_args.kwargs == {"existing": True}


def test_a_run_deleted_while_a_story_is_saved(client, store, results):
    def gone(*_, **__):
        store.run.side_effect = lambda run_id: None
        raise Missing("s")

    store.save_story.side_effect = gone
    answer = client.post("stories", json=STORY)
    assert answer.status_code == 422
    assert answer.json()["detail"][0]["path"] == "blocks.0.run_id"


def test_a_text_that_this_version_refuses_can_still_be_read(client, store):
    broken = SOURCE.replace("f: k", "f: k +")
    store.model.side_effect = lambda model_id: {**MODEL, "source": broken}
    answer = client.get("models/m").json()
    assert (answer["source"], answer["definition"]) == (broken, {})
    assert answer["problems"][0]["path"] == "flows.f"
    assert client.get("models/m/graph").status_code == 422


def test_turns_refuse_what_would_wait_too_long():
    turns, inside, leave = Turns(1, 1), threading.Event(), threading.Event()
    order = []

    def work(name):
        with turns:
            order.append(name)
            inside.set()
            leave.wait(10)

    threads = [threading.Thread(target=work, args=(n,)) for n in ("first", "second")]
    threads[0].start()
    assert inside.wait(10)
    threads[1].start()
    deadline = time.monotonic() + 10
    while turns._places.acquire(blocking=False):  # until the second has the last place
        turns._places.release()
        assert time.monotonic() < deadline
    with pytest.raises(HTTPException) as refused, turns:
        pass
    assert refused.value.status_code == 503
    leave.set()
    for thread in threads:
        thread.join(10)
    assert order == ["first", "second"]
    with turns:
        pass  # all places are free again


def test_requests_that_wait_do_not_begin_during_a_shutdown():
    turns, answers = Turns(1, 1), []

    def ask():
        try:
            with turns:
                answers.append("began")
        except HTTPException as error:
            answers.append(error.status_code)

    with turns:
        waiting = threading.Thread(target=ask)
        waiting.start()
        CLOSING.set()
    waiting.join(10)
    CLOSING.clear()
    assert answers == [503]
    ask()
    assert answers == [503, "began"], "the place was given back"


def test_many_slow_requests_leave_threads_for_the_others(client):
    """All 40 threads would wait if every request could."""
    answers = []
    path = "models/m/tipping?parameter=k&from=0&to=1"

    def ask():
        answers.append(client.get(path).status_code)

    with client:
        with SLOW, SLOW:
            threads = [threading.Thread(target=ask) for _ in range(45)]
            for thread in threads:
                thread.start()
            deadline = time.monotonic() + 20
            while len(answers) < 39 and time.monotonic() < deadline:
                time.sleep(0.01)
            assert answers == [503] * 39, "six wait, the others are refused"
            assert client.get("models").status_code == 200
        for thread in threads:
            thread.join(20)
    assert 503 not in answers[39:]


def test_waiting_does_not_count_as_simulating(client, monkeypatch):
    monkeypatch.setattr(models, "_LIVE_SECONDS", 0.5)
    answers = []
    body = {"source": SOURCE, "format": "yaml"}

    def ask():
        answers.append(client.post("models/live", json=body).status_code)

    client.post("models/live", json=body)  # compiles
    with LIVE, LIVE, LIVE, LIVE:
        thread = threading.Thread(target=ask)
        thread.start()
        time.sleep(0.8)
    thread.join(20)
    assert answers == [200]


def test_live_simulations_refuse_many_agents(client):
    source = (
        SOURCE + "agents: {p: {count: 5, max_count: 200001, states: [a, b], initial_state: a, "
        "transitions: [{from: a, to: b, rate: 0.1}]}}\n"
    )
    answer = client.post("models/live", json={"source": source, "format": "yaml"})
    assert answer.status_code == 413


def test_measurements_for_a_long_document(client):
    source = SOURCE + "# " + "x" * 1_200_000
    options = {"time": "week", "series": [{"column": "cases", "name": "seen"}]}
    body = {"source": source, "format": "yaml", "options": options}
    answer = client.post(
        "models/data/import",
        files={"file": ("a.csv", b"week,cases\n1,2\n2,3\n")},
        data={"body": json.dumps(body)},
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["series"][0]["points"] == 2


def test_numbers_that_the_database_cannot_hold(client, store):
    assert client.get(f"models/m/versions/{10**20}").status_code == 422
    store.version.assert_not_called()


def test_large_results_are_not_kept(monkeypatch):
    def output(rows):
        table = pd.DataFrame({"x": np.zeros(rows)})
        found = create_autospec(RunOutput, instance=True)
        found.tables = {"series": table}
        return found

    sizes = {"a": 100, "b": 100, "large": 10_000}
    load = create_autospec(RunOutput.load, side_effect=lambda folder: output(sizes[folder.name]))
    monkeypatch.setattr(RunOutput, "load", load)
    kept = dependencies.Results(limit=1500)

    def loads(*names):
        load.reset_mock()
        for name in names:
            kept(Path(name))
        return load.call_count

    assert loads("a", "a") == 1
    assert loads("large", "large", "a") == 2, "a large result does not push out the others"
    assert loads("b", "b") == 1
    assert loads("a") == 1, "the oldest makes room"


def test_huge_results_are_not_exported_as_json(client, results, monkeypatch):
    monkeypatch.setattr(result_routes, "_JSON_VALUES", 10)
    assert client.get("runs/r/export.json").status_code == 413
    assert client.get("runs/r/export.csv").status_code == 200


@pytest.mark.parametrize(
    ("path", "function"),
    [("loops", "loop_scores"), ("causes?variable=s&from=0&to=9", "causes")],
)
def test_an_explanation_repeats_the_run(client, store, results, monkeypatch, path, function):
    request = {"kind": "simulate", "seed": 7, "time": {"stop": 9}}
    store.run.side_effect = lambda run_id: {**RUN, "request": request}
    mock = create_autospec(getattr(dominance, function), return_value={})
    monkeypatch.setattr(dominance, function, mock)
    assert client.get(f"runs/r/{path}").status_code == 200
    assert mock.call_args.kwargs["seed"] == 7
    assert mock.call_args.kwargs["time"].stop == 9
    assert {"k": 2} in mock.call_args.args


def test_names_of_array_elements_are_not_split():
    assert result_routes._split_names("x[a,b], y,") == ["x[a,b]", "y"]


@pytest.fixture
def guarded():
    settings = Settings(max_upload_bytes=1000, allowed_hosts=["models.example.org"])
    return TestClient(main.create_app(settings), base_url="http://test/api/v1")


def test_the_application_limits_requests(guarded, monkeypatch):
    answer = guarded.post("models", content=b"x" * (main._LARGEST_DOCUMENT + 1001))
    assert answer.status_code == 413


@pytest.mark.parametrize(
    ("method", "headers", "status"),
    [
        ("GET", {"Host": "models.example.org"}, 200),
        ("GET", {"Host": "other.example.org"}, 403),
        ("POST", {"Origin": "http://["}, 403),
    ],
)
def test_the_application_refuses_strangers(guarded, method, headers, status):
    path = "health" if method == "GET" else "models/validate"
    answer = guarded.request(method, path, headers=headers)
    assert answer.status_code == status
