"""Every route with the store, the runner, the cache and Redis mocked."""

import sqlite3
import time
from unittest.mock import create_autospec

import pytest
import redis
from fastapi.testclient import TestClient

from stockflow import documents
from stockflow_api import main
from stockflow_api.cache import NoCache, RedisCache
from stockflow_api.jobs import CeleryRunner, LocalRunner, QueueUnavailable
from stockflow_api.routes import runs
from stockflow_api.settings import Settings

from .conftest import MODEL, RUN, SOURCE


def test_health_needs_no_service(client, store):
    store.active_runs.side_effect = sqlite3.OperationalError
    assert client.get("health").json()["status"] == "ok"


def test_readiness(client, store, broker, monkeypatch):
    monkeypatch.setattr(documents, "available", lambda: ["docx"])
    expected = {"ready": True, "database": True, "queue": "celery", "redis": True}
    expected["documents"] = ["docx"]
    assert client.get("ready").json() == expected
    broker.ping.side_effect = redis.ConnectionError
    response = client.get("ready")
    assert (response.status_code, response.json()["redis"]) == (503, False)
    store.active_runs.side_effect = sqlite3.OperationalError
    assert client.get("ready").json()["database"] is False


def test_models_are_read(client):
    assert [m["id"] for m in client.get("models").json()] == ["m"]
    assert client.get("models/m").json()["definition"]["constants"] == {"k": 2}
    assert {n["id"] for n in client.get("models/m/graph").json()["nodes"]} == {"k", "s", "f"}
    assert client.get("models/x").status_code == 404


def test_models_are_written(client, store):
    store.model.side_effect = lambda model_id: dict(MODEL)
    assert client.post("models", json={"source": SOURCE}).status_code == 201
    assert client.put("models/m", json={"source": SOURCE}).status_code == 200
    assert store.save_model.call_args.args[0]["id"] == "m"
    store.save_model.return_value = False  # deleted since the request began
    assert client.put("models/m", json={"source": SOURCE}).status_code == 404
    store.save_model.return_value = True
    assert client.post("models/m/duplicate").status_code == 201
    assert store.save_model.call_args.args[0]["title"] == "tank (copy)"
    assert client.delete("models/m").status_code == 204
    store.delete_model.assert_called_once_with("m")


def test_invalid_and_bundled_models_are_not_saved(client, store):
    response = client.post("models", json={"source": "name: ["})
    assert response.status_code == 422
    assert set(response.json()["detail"][0]) == {"path", "message"}
    store.model.side_effect = lambda model_id: {**MODEL, "builtin": True}
    assert client.put("models/m", json={"source": SOURCE}).status_code == 403
    assert client.delete("models/m").status_code == 403
    store.save_model.assert_not_called()
    store.delete_model.assert_not_called()


def test_validate_and_import_store_nothing(client, store):
    assert client.post("models/validate", json={"source": SOURCE}).json()["valid"]
    assert not client.post("models/validate", json={"source": "name: ["}).json()["valid"]
    file = {"file": ("a.mdl", b"x = 1 ~~|")}
    assert "x: 1" in client.post("models/import/vensim", files=file).json()["source"]
    big = {"file": ("a.mdl", b"x" * 1001)}
    assert client.post("models/import/vensim", files=big).status_code == 413
    assert store.mock_calls == []


def test_a_run_is_stored_before_it_is_queued(client, store, jobs):
    order = []
    store.add_run.side_effect = lambda row: order.append(("stored", row["id"]))
    jobs.submit.side_effect = lambda run_id: order.append(("queued", run_id))
    store.run.side_effect = lambda run_id: dict(RUN)
    assert client.post("runs", json={"model_id": "m", "name": " Mine "}).status_code == 202
    assert [step for step, _ in order] == ["stored", "queued"]
    assert order[0][1] == order[1][1]
    assert store.add_run.call_args.args[0]["name"] == "Mine"


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"model_id": "x"}, 404),
        ({"model_id": "m", "scenarios": ["nope"]}, 422),
        ({"model_id": "m", "surprise": 1}, 422),
        ({}, 422),
    ],
)
def test_bad_runs_never_reach_the_queue(client, store, jobs, body, status):
    assert client.post("runs", json=body).status_code == status
    store.add_run.assert_not_called()
    jobs.submit.assert_not_called()


def test_a_full_queue(client, store, jobs):
    store.active_runs.return_value = ["a", "b"]
    assert client.post("runs", json={"model_id": "m"}).status_code == 429
    jobs.submit.assert_not_called()


def test_an_unreachable_queue_leaves_no_run_behind(client, store, jobs):
    jobs.submit.side_effect = QueueUnavailable("refused")
    assert client.post("runs", json={"model_id": "m"}).status_code == 503
    store.delete_run.assert_called_once_with(store.add_run.call_args.args[0]["id"])


def test_runs_are_listed_and_read(client, store):
    assert client.get("runs?model_id=m&limit=5").json()[0]["id"] == "r"
    store.runs.assert_called_once_with("m", 5)
    assert client.get("runs?limit=0").status_code == 422
    assert client.get("runs/r").json()["duration_ms"] == 5
    assert client.get("runs/x").status_code == 404


def test_cancel_and_delete_depend_on_the_status(client, store):
    client.post("runs/r/cancel")
    store.request_cancel.assert_not_called()
    assert client.delete("runs/r").status_code == 204
    store.delete_run.assert_called_once_with("r")
    store.run.side_effect = lambda run_id: {**RUN, "status": "running"}
    client.post("runs/r/cancel")
    store.request_cancel.assert_called_once_with("r")
    assert client.delete("runs/r").status_code == 409


def test_events_send_changes_until_the_run_ends(client, store, monkeypatch):
    monkeypatch.setattr(runs, "_EVENT_SECONDS", 0)
    states = [{**RUN, "status": "running", "progress": p} for p in (0, 0, 0.5)]
    monkeypatch.setattr(runs, "_KEEPALIVE_SECONDS", 0)
    replies = iter([RUN, *states, RUN])
    store.run.side_effect = lambda run_id: dict(next(replies))
    response = client.get("runs/r/events", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in response.headers, "compression would hold events back"
    assert ": keep-alive" in response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text.count("event: run") == 3, "the repeated state is sent once"


def test_results_and_exports(client, store, results, tmp_path):
    store.run_folder.return_value = tmp_path
    (tmp_path / "series.parquet").write_bytes(b"PAR1")
    assert client.get("runs/r/results?variables=s").json()["kind"] == "simulate"
    assert client.get("runs/r/results?variables=nope").status_code == 422
    assert client.get("runs/r/export.csv").text.startswith("scenario,time")
    assert client.get("runs/r/export.json").json()["kind"] == "simulate"
    assert client.get("runs/r/export.parquet").content == b"PAR1"
    report = client.get("runs/r/report.html?theme=dark")
    assert "sandbox" in report.headers["content-security-policy"]


@pytest.fixture
def writer(monkeypatch):
    mock = create_autospec(documents.write_document, return_value=b"%PDF")
    monkeypatch.setattr(documents, "write_document", mock)
    return mock


def test_documents_are_made_once(client, cache, results, writer):
    answer = client.get("runs/r/report.pdf")
    assert (answer.status_code, answer.content) == (200, b"%PDF")
    assert answer.headers["content-type"] == "application/pdf"
    assert 'filename="tank-r.pdf"' in answer.headers["content-disposition"]
    assert writer.call_args.args[1] == "pdf"
    assert writer.call_args.args[3], "with equations"
    key = cache.get.call_args.args[0]
    cache.set.assert_called_once_with(key, b"%PDF")
    cache.get.return_value = b"kept"
    assert client.get("runs/r/report.pdf").content == b"kept"
    writer.assert_called_once()
    client.get("runs/r/report.docx")
    assert cache.get.call_args.args[0] != key


@pytest.mark.parametrize(
    ("error", "status"),
    [(documents.MissingProgram("install pandoc"), 501),
     (documents.DocumentError("! Undefined"), 500)],
)  # fmt: skip
def test_documents_that_cannot_be_made(client, cache, results, writer, error, status):
    writer.side_effect = error
    answer = client.get("runs/r/report.pdf")
    assert (answer.status_code, answer.json()["detail"]) == (status, str(error))
    cache.set.assert_not_called()
    assert client.get("runs/r/report.exe").status_code == 422


def test_results_that_are_not_there(client, store, tmp_path):
    store.run_folder.return_value = tmp_path / "gone"
    assert client.get("runs/r/results").status_code == 410
    store.run.side_effect = lambda run_id: {**RUN, "status": "failed"}
    for path in ("results", "charts/chart-1.png", "report.html", "report.pdf", "export.csv"):
        assert client.get(f"runs/r/{path}").status_code == 409


def test_charts_are_cached_by_everything_that_changes_them(client, cache, results):
    chart = client.get("runs/r/results").json()["charts"][0]["id"]
    image = client.get(f"runs/r/charts/{chart}.png").content
    assert image.startswith(b"\x89PNG")
    for other in ("svg", "png?theme=dark", "png?engine=seaborn"):
        client.get(f"runs/r/charts/{chart}.{other}")
    keys = [call.args[0] for call in cache.set.call_args_list]
    assert len(set(keys)) == 4
    assert all("r" in key.split(":") for key in keys)
    cache.get.return_value = b"cached"
    response = client.get(f"runs/r/charts/{chart}.png")
    assert (response.content, response.headers["content-type"]) == (b"cached", "image/png")
    assert client.get(f"runs/r/charts/{chart}.html").content != b"cached"


def test_unknown_charts(client, cache, results):
    assert client.get("runs/r/charts/nope.png").status_code == 404
    assert client.get("runs/r/charts/nope.pdf").status_code == 422
    cache.set.assert_not_called()


def test_redis_decides_about_queue_and_cache(monkeypatch, store):
    monkeypatch.setattr(main, "LocalRunner", create_autospec(LocalRunner))
    client, jobs, cache = main._services(store, Settings(redis_url=None))
    assert client is None
    assert isinstance(jobs, LocalRunner)
    assert isinstance(cache, NoCache)
    client, jobs, cache = main._services(store, Settings(redis_url="redis://nowhere:1/0"))
    assert isinstance(client, redis.Redis)
    assert isinstance(jobs, CeleryRunner)
    assert isinstance(cache, RedisCache)


def test_the_application_starts_and_stops_its_services(
    monkeypatch, tmp_path, jobs, cache, broker, request
):
    monkeypatch.setattr(main, "_services", lambda store, settings: (broker, jobs, cache))
    monkeypatch.setattr(main, "_MAINTENANCE_SECONDS", 0.01)
    jobs.maintain.side_effect = [RuntimeError("database is busy"), *[None] * 10_000]
    settings = Settings(data_dir=tmp_path, examples_dir=request.config.rootpath / "examples")
    app = main.create_app(settings)
    with TestClient(app, base_url="http://test/api/v1") as client:
        jobs.start.assert_called_once_with()
        assert client.get("ready").json()["queue"] == "celery"
        assert client.get("runs/x/charts/c.png").status_code == 404
        created = client.post("models", json={"source": SOURCE}).json()
        assert client.post("runs", json={"model_id": created["id"]}).status_code == 202
        deadline = time.monotonic() + 5
        while jobs.maintain.call_count < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
    assert jobs.maintain.call_count >= 3, "one failure must not end the maintenance"
    jobs.submit.assert_called_once()
    jobs.close.assert_called_once_with()
    broker.close.assert_called_once_with()


def test_cross_origin_requests_need_a_setting():
    headers = {"Origin": "http://other"}
    closed = TestClient(main.create_app(Settings(cors_origins=[])))
    assert (
        "access-control-allow-origin" not in closed.get("/api/v1/health", headers=headers).headers
    )
    opened = TestClient(main.create_app(Settings(cors_origins=["http://other"])))
    allowed = opened.get("/api/v1/health", headers=headers).headers["access-control-allow-origin"]
    assert allowed == "http://other"


def test_serve_uses_the_settings(monkeypatch):
    calls = []
    monkeypatch.setattr("uvicorn.run", lambda app, **options: calls.append(options))
    monkeypatch.setattr(main, "get_settings", lambda: Settings(host="0.0.0.0", port=9))
    main.serve()
    assert calls == [{"host": "0.0.0.0", "port": 9, "timeout_graceful_shutdown": 5}]
