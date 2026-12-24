"""Stories, measured data, studies and tipping points through HTTP."""

import json

import pytest

from .helpers import SOURCE, create, start, wait

MODEL = (
    SOURCE.replace("unit: minute}", "unit: day, origin: 2024-01-01}")
    + """
data: {seen: {times: [2024-01-03, 2024-01-06, 2024-01-11, 2024-01-16], values: [9, 20, 32, 39]}}
calibration:
  leak:
    observations: [{variable: water, data: seen}]
    parameters: {outflow_fraction: {min: 0, max: 0.5}}
    samples: 300
"""
)
STUDIES = {
    "forecast": {"calibration": "leak", "cutoffs": ["2024-01-08"], "horizon": 10},
    "discovery": {
        "outcome": {"variable": "water", "min": 40},
        "parameters": {"outflow_fraction": {"min": 0, "max": 0.5}},
        "runs": 200,
    },
    "information": {
        "options": ["base", "leak"],
        "objective": {"variable": "water", "goal": "maximize"},
        "uncertain": {"inflow_rate": {"min": 1, "max": 9}},
        "runs": 200,
    },
}


@pytest.fixture
def model(client):
    model = create(client, MODEL)
    yield model
    client.delete(f"models/{model['id']}")


def test_a_story_keeps_its_run(client, model):
    run = wait(client, start(client, model_id=model["id"])["id"])
    assert client.get(f"runs/{run['id']}/results").json()["time"]["dates"][0] == "2024-01-01"
    blocks = [
        {"kind": "text", "markdown": "The *tank*."},
        {"kind": "chart", "run_id": run["id"], "variables": ["water"], "caption": "Water"},
        {"kind": "numbers", "run_id": run["id"], "variables": ["water"]},
        {
            "kind": "sliders",
            "run_id": run["id"],
            "constants": ["outflow_fraction"],
            "variables": ["water"],
        },
        {"kind": "diagram", "run_id": run["id"]},
    ]
    story = client.post("stories", json={"title": "Our tank", "blocks": blocks}).json()
    path = f"stories/{story['id']}"
    try:
        assert client.get(path).json()["runs"][run["id"]]["status"] == "succeeded"
        assert path[8:] in [s["id"] for s in client.get("stories").json()]
        assert client.delete(f"runs/{run['id']}").status_code == 409
        assert client.delete(f"models/{model['id']}").status_code == 409
        page = client.get(f"{path}/export.html").text
        assert "Our tank" in page
        assert "<script src" not in page
        assert client.put(path, json={"title": "Tank", "blocks": []}).json()["title"] == "Tank"
        assert client.delete(f"runs/{run['id']}").status_code == 204
    finally:
        assert client.delete(path).status_code == 204


@pytest.mark.parametrize(
    ("kind", "key"),
    [("forecast", "forecast"), ("discover", "discovery"), ("information", "information")],
)
def test_studies(client, model, kind, key):
    run = wait(client, start(client, model_id=model["id"], kind=kind, **{key: STUDIES[key]})["id"])
    assert run["status"] == "succeeded", run["error"]
    assert client.get(f"runs/{run['id']}/results").json()["kind"] == kind
    assert client.get(f"runs/{run['id']}/report.html").status_code == 200
    assert client.get(f"runs/{run['id']}/export.csv").status_code == 200


def test_measurements_are_imported(client):
    file = {"file": ("levels.csv", b"day,level\n2024-01-02,5\n2024-01-04,9.5\n", "text/csv")}
    preview = client.post("models/data/preview", files=file)
    assert preview.status_code == 200, preview.text
    options = {
        "time": "day",
        "series": [{"column": "level", "name": "level", "unit": "liter"}],
    }
    body = json.dumps({"source": MODEL, "format": "yaml", "options": options})
    response = client.post("models/data/import", files=file, data={"body": body})
    assert response.status_code == 200, response.text
    source = response.json()["source"]
    assert source.startswith("# A comment")
    checked = client.post("models/validate", json={"source": source}).json()
    assert checked["valid"], checked


def test_tipping_points_and_pages(client):
    query = {"parameter": "phosphorus_inflow", "from": 0, "to": 0.4}
    found = client.get("models/example-shallow-lake/tipping", params=query)
    assert found.status_code == 200, found.text
    folds = [p for p in found.json()["points"] if p["kind"] == "fold"]
    assert len(folds) >= 1
    for target in ("javascript", "html"):
        response = client.get(f"models/example-shallow-lake/export/{target}")
        assert response.status_code == 200
        assert "phosphorus" in response.text
