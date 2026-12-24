"""End-to-end tests through HTTP, for every way of running the API. See ``conftest.py``."""

import json

import pytest

from .helpers import SLOW, SOURCE, create, start, wait


def test_health_and_examples(client):
    assert client.get("health").json()["status"] == "ok"
    ready = client.get("ready")
    assert (ready.status_code, ready.json()["ready"]) == (200, True)
    models = [m for m in client.get("models").json() if m["builtin"]]
    assert len(models) == 17
    for model in models:
        graph = client.get(f"models/{model['id']}/graph").json()
        assert len(graph["nodes"]) > 3


def test_model_lifecycle(client):
    model = create(client)
    assert model["counts"]["stocks"] == 1
    assert model["definition"]["constants"]["inflow_rate"] == 5
    path = f"models/{model['id']}"
    changed = SOURCE.replace("title: Tank", "title: Bigger tank")
    assert client.put(path, json={"source": changed}).json()["title"] == "Bigger tank"
    copy = client.post(f"{path}/duplicate").json()
    assert copy["title"] == "Bigger tank (copy)"
    assert copy["source"].startswith("# A comment")
    assert client.delete(path).status_code == 204
    assert client.get(path).status_code == 404


def test_examples_are_read_only(client):
    path = "models/example-epidemic"
    assert client.put(path, json={"source": SOURCE}).status_code == 403
    assert client.delete(path).status_code == 403


@pytest.mark.parametrize("name", ["savings", "falling-rock", "epidemic"])
def test_every_format_can_be_duplicated(client, name):
    copy = client.post(f"models/example-{name}/duplicate").json()
    assert copy["title"].endswith("(copy)")
    assert not copy["builtin"]
    client.delete(f"models/{copy['id']}")


def test_validation_reports_errors_and_unit_warnings(client):
    def check(source):
        return client.post("models/validate", json={"source": source}).json()

    assert check(SOURCE) == {"valid": True, "errors": [], "warnings": []}
    broken = check(SOURCE.replace("* water", "* wine"))
    assert broken["errors"] == [{"path": "flows.draining", "message": "unknown variable 'wine'"}]
    odd = check(SOURCE.replace("filling: inflow_rate", "filling: {equation: '5', unit: kg}"))
    assert odd["valid"]
    assert odd["warnings"][0]["path"] == "stocks.water"
    response = client.post("models", json={"source": "name: [", "format": "yaml"})
    assert response.status_code == 422
    assert "cannot read YAML" in response.json()["detail"][0]["message"]


def test_vensim_import(client):
    text = b"x = INTEG(r, 1) ~~|r = 0.1*x ~~|FINAL TIME = 5 ~~|TIME STEP = 1 ~~|"
    result = client.post("models/import/vensim", files={"file": ("My model.mdl", text)}).json()
    assert result["warnings"] == []
    assert create(client, result["source"])["name"] == "my-model"
    too_big = client.post("models/import/vensim", files={"file": ("a.mdl", b"x" * 10_000_001)})
    assert too_big.status_code == 413
    binary = client.post("models/import/vensim", files={"file": ("a.vmf", b"\0\1")})
    assert binary.status_code == 422


def test_simulation_with_events_results_charts_and_exports(client):
    model = create(client)
    run = start(
        client,
        model_id=model["id"],
        kind="simulate",
        scenarios=["base", "leak"],
        overrides={"inflow_rate": 10},
        time={"stop": 40},
    )
    events = client.get(f"runs/{run['id']}/events").text
    last = json.loads(events.strip().split("data: ")[-1])
    assert last["status"] == "succeeded", last
    assert last["progress"] == 1
    assert last["duration_ms"] >= 0

    path = f"runs/{run['id']}"
    result = client.get(f"{path}/results", params={"variables": "water", "max_points": 30}).json()
    assert result["time"]["values"][-1] == 40
    assert len(result["time"]["values"]) <= 30
    assert [d["name"] for d in result["datasets"]] == ["base", "leak", "custom"]
    assert result["datasets"][2]["summary"]["water"]["final"] == pytest.approx(100, rel=0.03)
    assert client.get(f"{path}/results?variables=nope").status_code == 422

    chart = result["charts"][0]["id"]
    for query in ("", "?theme=dark&engine=seaborn"):
        assert client.get(f"{path}/charts/{chart}.png{query}").content.startswith(b"\x89PNG")
    assert "sandbox" in client.get(f"{path}/charts/{chart}.html").headers["content-security-policy"]
    assert client.get(f"{path}/charts/nope.svg").status_code == 404
    assert "Tank" in client.get(f"{path}/report.html?theme=dark").text
    csv = client.get(f"{path}/export.csv")
    assert csv.text.startswith("scenario,time,")
    assert len(csv.text.splitlines()) == 1 + 3 * 81
    assert client.get(f"{path}/export.parquet").content.startswith(b"PAR1")
    assert client.get(f"{path}/export.json").json()["kind"] == "simulate"

    assert client.get("runs", params={"model_id": model["id"]}).json()[0]["id"] == run["id"]
    assert client.delete(path).status_code == 204
    assert client.get(path).status_code == 404


def test_sensitivity_and_optimization(client):
    model_id = create(client)["id"]
    spec = {"runs": 50, "parameters": {"outflow_fraction": {"min": 0.05, "max": 0.5}}}
    first = start(client, model_id=model_id, kind="sensitivity", sensitivity=spec)
    named = start(
        client, model_id="example-predator-prey", kind="optimize", optimization="most_predators"
    )
    assert wait(client, first["id"])["status"] == "succeeded"
    assert wait(client, named["id"])["status"] == "succeeded"
    spread = client.get(f"runs/{first['id']}/results").json()
    assert len(spread["samples"]["finals"]["water"]) == 50
    assert spread["influence"]["water"]["outflow_fraction"] == pytest.approx(-1)
    best = client.get(f"runs/{named['id']}/results").json()
    assert best["best"]["value"] > best["baseline"]
    assert best["history"][-1]["evaluation"] == best["evaluations"]


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "simulate", "scenarios": ["nope"]},
        {"kind": "simulate", "overrides": {"nope": 1}},
        {"kind": "simulate", "time": {"step": -1}},
        {"kind": "simulate", "surprise": 1},
        {"kind": "sensitivity"},
        {"kind": "sensitivity", "sensitivity": {"parameters": {"nope": {"min": 0, "max": 1}}}},
        {"kind": "optimize", "optimization": "nope"},
    ],
)
def test_bad_requests_are_rejected_before_queueing(client, body):
    response = client.post("runs", json={"model_id": "example-epidemic", **body})
    assert response.status_code == 422
    assert response.json()["detail"][0]["message"]


def test_numeric_failure_is_explained(client):
    model = create(client, SOURCE.replace("* water", "* water / (time - 5)"))
    run = wait(client, start(client, model_id=model["id"], kind="simulate")["id"])
    assert run["status"] == "failed"
    assert "'draining' at time 5: division by zero" in run["error"]
    assert client.get(f"runs/{run['id']}/results").status_code == 409


def test_cancel_running_and_delete_model_with_runs(client):
    model = create(client, SLOW)
    first = start(client, model_id=model["id"], kind="simulate")
    wait(client, first["id"], until=("running",))
    assert client.delete(f"runs/{first['id']}").status_code == 409
    client.post(f"runs/{first['id']}/cancel")
    # A new process compiles its time loops first, and cannot stop while it does.
    assert wait(client, first["id"], seconds=90)["status"] == "cancelled"

    second = start(client, model_id=model["id"], kind="simulate")
    wait(client, second["id"], until=("running",))
    assert client.delete(f"models/{model['id']}").status_code == 204
    assert client.get(f"runs/{second['id']}").status_code == 404


def test_error_paths_do_not_expose_internals(client):
    spec = {"goal": "maximize", "variable": "infected", "parameters": {"infectivity": [0, 1]}}
    body = {"model_id": "example-epidemic", "kind": "optimize"}
    response = client.post("runs", json={**body, "optimization": {**spec, "max_evaluations": 1}})
    paths = [issue["path"] for issue in response.json()["detail"]]
    assert "optimization.max_evaluations" in paths
    assert not any("[" in path for path in paths)


def test_history_of_a_model(client):
    model = create(client)
    path = f"models/{model['id']}"
    definition = model["definition"]
    definition["constants"]["inflow_rate"] = 9
    body = {"source": model["source"], "format": "yaml", "definition": definition}
    changed = client.post("models/patch", json=body).json()
    assert changed["source"].startswith("# A comment")
    client.put(path, json=changed)
    assert [v["number"] for v in client.get(f"{path}/versions").json()] == [2, 1]
    assert client.get(f"{path}/versions/1").json()["source"] == SOURCE
    restored = client.post(f"{path}/versions/1/restore").json()
    assert restored["definition"]["constants"]["inflow_rate"] == 5
    assert len(client.get(f"{path}/versions").json()) == 3


def test_live_simulation_with_decisions(client):
    body = {"source": SOURCE, "format": "yaml", "variables": ["water"]}
    first = client.post("models/live", json=body).json()
    changed = client.post("models/live", json={**body, "decisions": {"inflow_rate": [[10, 0]]}})
    before, after = (r["datasets"][0]["series"]["water"] for r in (first, changed.json()))
    middle = len(before) // 2
    assert after[:middle] == pytest.approx(before[:middle])
    assert after[-1] < before[-1] / 2


def test_a_game_is_saved_and_explained_as_a_run(client):
    model = create(client)
    decisions = {"inflow_rate": [[10, 0]]}
    live = {"source": SOURCE, "format": "yaml", "decisions": decisions}
    expected = client.post("models/live", json=live).json()["datasets"][0]
    run = wait(client, start(client, model_id=model["id"], decisions=decisions)["id"])
    path = f"runs/{run['id']}"
    found = client.get(f"{path}/results").json()
    assert found["datasets"][0]["summary"]["water"] == expected["summary"]["water"]
    # The explanation repeats the run with its decisions: the changes add up to the saved ones.
    times, water = found["time"]["values"], found["datasets"][0]["series"]["water"]
    query = {"variable": "water", "from": times[0], "to": times[-1]}
    causes = client.get(f"{path}/causes", params=query).json()
    assert causes["after"] == pytest.approx(water[-1])
    explained = causes["other"] + sum(cause["contribution"] for cause in causes["causes"])
    assert explained == pytest.approx(water[-1] - water[0])


def test_equations_equilibria_and_programs(client):
    model = create(client)
    path = f"models/{model['id']}"
    equations = {e["id"]: e for e in client.get(f"{path}/equations").json()["equations"]}
    assert "frac" in equations["water"]["latex"]
    points = client.get(f"{path}/equilibria", params={"overrides": "{}"}).json()["points"]
    assert [(p["stability"], p["values"]["water"]) for p in points] == [
        ("stable", pytest.approx(50))
    ]
    for target in ("latex", "python", "julia", "matlab", "r"):
        file = client.get(f"{path}/export/{target}")
        assert file.status_code == 200
        assert "attachment" in file.headers["content-disposition"]


def test_a_simulation_explains_itself(client):
    run = start(client, model_id="example-predator-prey", kind="simulate")
    assert wait(client, run["id"])["status"] == "succeeded"
    path = f"runs/{run['id']}"
    loops = client.get(f"{path}/loops").json()
    assert {loop["polarity"] for loop in loops["loops"]} >= {"R", "B"}
    query = {"variable": "prey", "from": 1, "to": 3}
    causes = client.get(f"{path}/causes", params=query).json()
    explained = sum(c["contribution"] for c in causes["causes"]) + causes["other"]
    assert explained == pytest.approx(causes["after"] - causes["before"])
    assert client.get(f"{path}/source").json()["source"].count("version: 1") == 1


def test_calibration_policy_and_tests(client):
    model_id = "example-epidemic"
    small = {
        "observations": [{"variable": "infected", "data": "reported_cases", "error": "lognormal"}],
        "parameters": {"infectivity": {"min": 0.01, "max": 0.1}},
        "samples": 1000,
    }
    policy = {
        "objectives": [
            {"variable": "infected", "goal": "minimize", "reduce": "max"},
            {"variable": "contacts", "goal": "maximize", "reduce": "mean"},
        ],
        "parameters": {"distancing_effect": [0, 0.9]},
        "population": 16,
        "generations": 5,
    }
    runs = [
        start(client, model_id=model_id, kind="calibrate", calibration=small),
        start(client, model_id=model_id, kind="policy", policy=policy),
        start(client, model_id=model_id, kind="test"),
    ]
    for run in runs:
        done = wait(client, run["id"])
        assert done["status"] == "succeeded", done
    calibrated, searched, tested = (client.get(f"runs/{r['id']}/results").json() for r in runs)
    found = calibrated["parameters"]["infectivity"]
    assert found["p05"] < 0.05 < found["p95"] or abs(found["mean"] - 0.05) < 0.01
    assert len(searched["front"]) > 3
    assert tested["failed"] == 0, [t for t in tested["tests"] if not t["passed"]]
    for run in runs:
        assert client.get(f"runs/{run['id']}/report.html").status_code == 200
        assert client.get(f"runs/{run['id']}/export.csv").status_code == 200


@pytest.mark.parametrize("name", ["contagion-network", "clinic", "lake-chain", "share-price"])
def test_every_kind_of_model_runs(client, name):
    run = start(client, model_id=f"example-{name}", kind="simulate")
    assert wait(client, run["id"])["status"] == "succeeded"
    result = client.get(f"runs/{run['id']}/results").json()
    assert all(d["series"] for d in result["datasets"])
    for chart in result["charts"]:
        assert client.get(f"runs/{run['id']}/charts/{chart['id']}.svg").status_code == 200
