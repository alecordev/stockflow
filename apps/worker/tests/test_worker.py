"""The worker with Celery's transport and the execution of runs mocked."""

from unittest.mock import Mock, call, create_autospec

import pytest
from celery import Celery

from stockflow_jobs import JobSettings, Store
from stockflow_jobs.execution import execute
from stockflow_jobs.queue import RUN_TASK
from stockflow_worker import main as worker


@pytest.fixture
def settings(tmp_path):
    return JobSettings(redis_url="redis://nowhere:1/0", data_dir=tmp_path, workers=3)


def test_the_task_executes_the_run(monkeypatch, settings, tmp_path):
    mock = create_autospec(execute)
    monkeypatch.setattr(worker, "execute", mock)
    worker.create_worker(settings).tasks[RUN_TASK]("run-1")
    mock.assert_called_once_with("run-1", str(tmp_path.resolve()), settings.run_timeout_seconds)


def test_redis_is_required(tmp_path):
    with pytest.raises(SystemExit, match="STOCKFLOW_REDIS_URL"):
        worker.create_worker(JobSettings(data_dir=tmp_path, redis_url=None))


@pytest.mark.parametrize(("platform", "pool"), [("linux", "prefork"), ("win32", "solo")])
def test_arguments(settings, platform, pool):
    arguments = worker.arguments(settings, platform)
    assert arguments[0] == "worker"
    assert {f"--pool={pool}", "--concurrency=3"} <= set(arguments)


def test_a_new_process_joins_the_pool_before_it_warms_up(monkeypatch):
    calls = Mock()
    for name in ("join_pool", "warm_up_in_background"):
        calls.attach_mock(create_autospec(getattr(worker, name)), name)
        monkeypatch.setattr(worker, name, getattr(calls, name))
    worker._process_started(sender=None)
    assert calls.mock_calls == [call.join_pool(), call.warm_up_in_background()]


def test_main_prepares_the_database_and_starts(monkeypatch, settings):
    app = create_autospec(Celery, instance=True)
    store = create_autospec(Store)
    monkeypatch.setattr(worker, "JobSettings", lambda: settings)
    monkeypatch.setattr(worker, "create_worker", lambda _: app)
    monkeypatch.setattr(worker, "Store", store)
    worker.main()
    store.return_value.prepare.assert_called_once_with()
    app.worker_main.assert_called_once_with(worker.arguments(settings))
