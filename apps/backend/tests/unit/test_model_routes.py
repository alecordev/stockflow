"""Routes that change, explain and export models, with the store mocked."""

import pytest

from stockflow import compile_model, loads, run_scenarios, symbolic
from stockflow.results import from_simulations
from stockflow_api import dependencies
from stockflow_api.routes import models

from .conftest import MODEL, RUN, SOURCE, STAMP

VERSION = {"number": 3, "created_at": STAMP, "title": "tank", "format": "yaml", "source": SOURCE}


def test_versions_are_listed_read_and_restored(client, store):
    store.versions.return_value = [VERSION]
    store.version.side_effect = lambda model_id, number: dict(VERSION) if number == 3 else None
    assert client.get("models/m/versions").json()[0].keys() == {
        "number", "created_at", "title", "format",
    }  # fmt: skip
    assert client.get("models/m/versions/3").json()["source"] == SOURCE
    assert client.get("models/m/versions/9").status_code == 404
    assert client.post("models/m/versions/3/restore").status_code == 200
    assert store.save_model.call_args.args[0]["source"] == SOURCE
    store.model.side_effect = lambda model_id: {**MODEL, "builtin": True}
    assert client.post("models/m/versions/3/restore").status_code == 403


def test_patch_keeps_comments(client):
    source = "# Mine\n" + SOURCE
    definition = client.get("models/m").json()["definition"]
    definition["constants"]["k"] = 9
    body = {"source": source, "format": "yaml", "definition": definition}
    changed = client.post("models/patch", json=body).json()
    assert changed["source"].startswith("# Mine\n")
    assert "k: 9" in changed["source"]
    broken = client.post("models/patch", json={**body, "definition": {"name": "No"}})
    assert broken.status_code == 422


def test_live_simulation(client, store):
    body = {"source": SOURCE, "format": "yaml", "time": {"stop": 10}, "variables": ["s"]}
    result = client.post("models/live", json=body).json()
    assert result["datasets"][0]["series"]["s"][-1] == 21
    result = client.post("models/live", json={**body, "overrides": {"k": 1}}).json()
    assert [(d["name"], d["series"]["s"][-1]) for d in result["datasets"]] == [("custom", 11)]
    decided = {**body, "decisions": {"k": [[4, 0]]}, "overrides": {"k": 1}}
    result = client.post("models/live", json=decided).json()
    assert result["datasets"][0]["series"]["s"][-1] == 5
    assert store.mock_calls == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"decisions": {"s": [[1, 2]]}}, "not a constant"),
        ({"source": SOURCE.replace("f: k", "f: k / (time - 3)")}, "division by zero"),
        ({"scenarios": ["nope"]}, "unknown scenario"),
    ],
)
def test_live_problems_are_explained(client, change, message):
    response = client.post("models/live", json={"source": SOURCE, "format": "yaml", **change})
    assert response.status_code == 422
    assert message in response.json()["detail"][0]["message"]


def test_live_simulation_stops_when_it_takes_too_long(client, monkeypatch):
    monkeypatch.setattr(models, "_LIVE_SECONDS", -1)
    response = client.post("models/live", json={"source": SOURCE, "format": "yaml"})
    assert response.status_code == 413
    assert "too long to run live" in response.json()["detail"]


def test_live_simulation_refuses_large_requests(client):
    body = {"source": SOURCE, "format": "yaml", "time": {"stop": 2_000_000}}
    assert client.post("models/live", json=body).status_code == 413


def test_equations_equilibria_and_export(client, monkeypatch):
    found = client.get("models/m/equations").json()["equations"]
    assert {"id", "label", "kind", "unit", "doc", "text", "latex"} == found[0].keys()
    asked = []

    def equilibria(compiled, overrides):
        asked.append(overrides)
        return {"points": [], "message": "none"}

    monkeypatch.setattr(symbolic, "equilibria", equilibria)
    answer = client.get("models/m/equilibria", params={"overrides": '{"k": 1}'})
    assert (answer.json()["message"], asked) == ("none", [{"k": 1.0}])
    for bad in ("[1]", "{", '{"k": "x"}'):
        assert client.get("models/m/equilibria", params={"overrides": bad}).status_code == 422
    file = client.get("models/m/export/python")
    assert 'filename="tank.py"' in file.headers["content-disposition"]
    compile(file.text, "tank.py", "exec")
    assert client.get("models/m/export/cobol").status_code == 422


def test_latex_import(client):
    body = {"text": r"\frac{dx}{dt} = -a x, \quad x(0) = 3", "name": "decay"}
    source = client.post("models/import/latex", json=body).json()["source"]
    model = loads(source)
    assert (model.name, list(model.stocks), list(model.constants)) == ("decay", ["x"], ["a"])
    assert client.post("models/import/latex", json={"text": r"\frac{"}).status_code == 422


def test_simulations_are_explained(client, store, monkeypatch):
    source = SOURCE.replace("f: k", "f: k * s / 10")
    model = compile_model(loads(source))
    output = from_simulations(model, run_scenarios(model))
    monkeypatch.setattr(dependencies, "load_output", lambda folder: output)
    run = {**RUN, "source": source, "format": "yaml", "request": {"time": {"stop": 20}}}
    store.run.side_effect = lambda run_id: dict(run)
    executed = client.get("runs/r/source").json()
    assert (executed["source"], executed["format"]) == (source, "yaml")
    assert "k" in executed["definition"]["constants"]
    assert {node["id"] for node in executed["graph"]["nodes"]} == {"k", "s", "f"}
    loops = client.get("runs/r/loops").json()
    assert loops["time"]["values"][-1] == 20
    assert [loop["polarity"] for loop in loops["loops"]] == ["R"]
    causes = client.get("runs/r/causes", params={"variable": "s", "from": 0, "to": 10}).json()
    assert [c["id"] for c in causes["causes"]] == ["f"]
    assert client.get("runs/r/loops", params={"dataset": "nope"}).status_code == 404
    output.meta["kind"] = "optimize"
    assert client.get("runs/r/loops").status_code == 409
