"""Everything the API needs, mocked."""

from unittest.mock import create_autospec

import pytest
import redis
from fastapi.testclient import TestClient

from stockflow import compile_model, documents, loads, run_scenarios
from stockflow.results import from_simulations
from stockflow_api import dependencies, main
from stockflow_api.cache import Cache
from stockflow_api.jobs import Runner
from stockflow_api.limits import CLOSING
from stockflow_api.settings import Settings
from stockflow_jobs import Store

SOURCE = "name: tank\nconstants: {k: 2}\nstocks: {s: {initial: 1, inflows: [f]}}\nflows: {f: k}\n"
STAMP = "2026-01-01T00:00:00.000+00:00"
MODEL = {
    "id": "m", "name": "tank", "title": "tank", "description": "", "tags": [], "builtin": False,
    "format": "yaml", "source": SOURCE, "created_at": STAMP, "updated_at": STAMP,
    "counts": {"stocks": 1, "flows": 1, "auxiliaries": 0, "constants": 1, "lookups": 0},
}  # fmt: skip
RUN = {
    "id": "r", "model_id": "m", "model_title": "tank", "kind": "simulate", "name": "Simulation",
    "status": "succeeded", "progress": 1, "message": "Finished", "error": None, "request": {},
    "created_at": STAMP, "started_at": STAMP, "finished_at": STAMP, "duration_ms": 5,
    "source": SOURCE, "format": "yaml",
}  # fmt: skip


@pytest.fixture(autouse=True)
def reopened():
    """An application that ended in a test closed its limits for the whole process."""
    yield
    CLOSING.clear()
    documents.start()


@pytest.fixture
def store():
    mock = create_autospec(Store, instance=True)
    mock.model.side_effect = lambda model_id: dict(MODEL) if model_id == "m" else None
    mock.run.side_effect = lambda run_id: dict(RUN) if run_id == "r" else None
    mock.models.return_value = [MODEL]
    mock.runs.return_value = [RUN]
    mock.active_runs.return_value = []
    return mock


@pytest.fixture
def jobs():
    mock = create_autospec(Runner, instance=True)
    mock.name = "celery"
    return mock


@pytest.fixture
def cache():
    mock = create_autospec(Cache, instance=True)
    mock.get.return_value = None
    return mock


@pytest.fixture
def broker():
    mock = create_autospec(redis.Redis, instance=True)
    mock.ping.return_value = True
    return mock


@pytest.fixture
def client(store, jobs, cache, broker):
    settings = Settings(max_queued_runs=2, max_upload_bytes=1000)
    app = main.create_app(settings)
    app.dependency_overrides = {
        dependencies.get_store: lambda: store,
        dependencies.get_jobs: lambda: jobs,
        dependencies.get_cache: lambda: cache,
        dependencies.get_redis: lambda: broker,
        dependencies.get_app_settings: lambda: settings,
    }
    # Without "with", the lifespan does not run: no database, pool or connection is opened.
    return TestClient(app, base_url="http://test/api/v1")


@pytest.fixture
def results(monkeypatch):
    model = compile_model(loads(SOURCE))
    output = from_simulations(model, run_scenarios(model))
    monkeypatch.setattr(dependencies, "load_output", lambda folder: output)
