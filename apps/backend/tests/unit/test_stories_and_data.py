"""Stories, measured data and tipping points. The engine's part is replaced where it is slow."""

import json

import pytest

from stockflow import continuation, standalone, tables
from stockflow_jobs.store import InUse

from .conftest import RUN, SOURCE, STAMP

TEXT = {"kind": "text", "markdown": "Hello"}
CHART = {"kind": "chart", "run_id": "r", "variables": ["s"]}
STORY = {
    "id": "x", "title": "Water", "description": "", "blocks": [TEXT, CHART],
    "created_at": STAMP, "updated_at": STAMP,
}  # fmt: skip


@pytest.fixture
def stories(store, results):
    store.stories.return_value = [STORY]
    store.story.side_effect = lambda story_id: dict(STORY) if story_id == "x" else None
    return store


def test_stories_are_listed_and_read(client, stories):
    assert client.get("stories").json()[0]["blocks"] == 2
    story = client.get("stories/x").json()
    assert list(story["runs"]) == ["r"]
    assert client.get("stories/nope").status_code == 404
    assert client.delete("stories/x").status_code == 204
    stories.delete_story.assert_called_once_with("x")


def test_a_story_is_saved_with_the_runs_it_shows(client, stories):
    stories.story.side_effect = lambda story_id: {**STORY, "id": story_id}
    body = {"title": "Water", "blocks": [TEXT, CHART, CHART]}
    assert client.post("stories", json=body).status_code == 201
    row, runs = stories.save_story.call_args.args
    assert (row["title"], len(row["blocks"]), runs) == ("Water", 3, ["r"])
    assert client.put("stories/x", json=body).status_code == 200
    assert stories.save_story.call_args.args[0]["id"] == "x"


@pytest.mark.parametrize(
    ("block", "path"),
    [
        ({**CHART, "run_id": "nope"}, "blocks.0.run_id"),
        ({**CHART, "variables": ["nope"]}, "blocks.0.variables"),
        ({**CHART, "variables": []}, "blocks.0.chart"),
        ({**CHART, "variables": [], "chart": "nope"}, "blocks.0.chart"),
        ({**CHART, "datasets": ["nope"]}, "blocks.0.dataset"),
        ({"kind": "numbers", "run_id": "r", "variables": []}, "blocks.0.variables"),
        (
            {"kind": "sliders", "run_id": "r", "constants": ["s"], "variables": ["s"]},
            "blocks.0.constants",
        ),
        ({"kind": "map", "run_id": "r", "map": "nope"}, "blocks.0.map"),
    ],
)
def test_blocks_must_fit_their_run(client, stories, block, path):
    response = client.post("stories", json={"title": "Water", "blocks": [block]})
    assert response.status_code == 422
    assert response.json()["detail"][0]["path"] == path
    stories.save_story.assert_not_called()


def test_only_finished_runs_can_be_shown(client, stories):
    stories.run.side_effect = lambda run_id: {**RUN, "status": "running"}
    response = client.post("stories", json={"title": "Water", "blocks": [CHART]})
    assert response.json()["detail"][0]["path"] == "blocks.0.run_id"


def test_a_story_is_exported_with_its_results(client, stories, monkeypatch):
    seen = []

    def page(title, description, blocks, theme=None):
        seen.extend(blocks)
        return f"<title>{title}</title>"

    monkeypatch.setattr(standalone, "story_page", page)
    response = client.get("stories/x/export.html")
    assert response.text == "<title>Water</title>"
    assert "attachment" in response.headers["content-disposition"]
    assert "sandbox" in response.headers["content-security-policy"]
    assert seen[0].output is None
    assert seen[1].output.kind == "simulate"


def test_runs_and_models_of_a_story_stay(client, store):
    store.delete_run.side_effect = InUse("r")
    store.delete_model.side_effect = InUse("m")
    for path in ("runs/r", "models/m"):
        response = client.delete(path)
        assert response.status_code == 409
        assert "story" in response.json()["detail"]


def test_measured_data(client, monkeypatch):
    seen = []
    monkeypatch.setattr(tables, "preview", lambda *a: seen.append(a) or {"rows": 1})
    file = {"file": ("d.csv", b"t,x\n0,1\n")}
    assert client.post("models/data/preview", files=file).json() == {"rows": 1}
    assert seen == [(b"t,x\n0,1\n", "d.csv", None)]
    large = {"file": ("d.csv", b"0" * 1001)}
    assert client.post("models/data/preview", files=large).status_code == 413
    body = json.dumps({"source": SOURCE, "format": "yaml", "options": {"nope": 1}})
    response = client.post("models/data/import", files=file, data={"body": body})
    assert response.status_code == 422
    assert response.json()["detail"][0]["path"].startswith("options")


def test_tipping_points(client, monkeypatch):
    seen = []

    def find(model, parameter, low, high, overrides=None, *, cycles=True, seconds=10):
        seen.append((parameter, low, high, overrides, cycles))
        return {"branches": []}

    monkeypatch.setattr(continuation, "tipping_points", find)
    query = {"parameter": "k", "from": 0, "to": 4, "overrides": '{"k": 1}', "cycles": False}
    assert client.get("models/m/tipping", params=query).json() == {"branches": []}
    assert seen == [("k", 0, 4, {"k": 1}, False)]
    bad = client.get("models/m/tipping", params={**query, "overrides": "[1]"})
    assert bad.json()["detail"][0]["path"] == "overrides"
