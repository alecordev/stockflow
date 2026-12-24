from pathlib import Path

import pytest
from pydantic import ValidationError

from stockflow_jobs import JobSettings
from stockflow_jobs.queue import HARD_LIMIT_MARGIN, QUEUE, make_celery


def test_celery_is_configured_for_long_runs():
    app = make_celery("redis://nowhere:1/0", 100)
    assert app.conf.broker_url == "redis://nowhere:1/0"
    assert app.conf.task_default_queue == QUEUE
    assert app.conf.task_time_limit == 100 + HARD_LIMIT_MARGIN
    # Together these keep a worker from holding runs that another one could start.
    assert app.conf.task_acks_late
    assert app.conf.worker_prefetch_multiplier == 1
    assert app.conf.task_publish_retry is False, "the API answers instead of retrying"
    assert app.conf.worker_cancel_long_running_tasks_on_connection_loss is False
    assert app.conf.accept_content == ["json"], "pickle would let Redis execute code"


def test_only_who_publishes_limits_the_time_for_an_answer():
    options = make_celery("redis://nowhere:1/0", 100).conf.broker_transport_options
    assert "socket_timeout" not in options, "a worker waits for messages"
    app = make_celery("redis://nowhere:1/0", 100, answer_seconds=5)
    assert app.conf.broker_transport_options["socket_timeout"] == 5


def test_settings_come_from_the_environment(monkeypatch):
    for name in ("REDIS_URL", "DATA_DIR", "WORKERS"):
        monkeypatch.delenv(f"STOCKFLOW_{name}", raising=False)
    assert JobSettings().redis_url is None
    monkeypatch.setenv("STOCKFLOW_REDIS_URL", "redis://r/0")
    monkeypatch.setenv("STOCKFLOW_DATA_DIR", "/somewhere")
    settings = JobSettings()
    assert (settings.redis_url, settings.data_dir) == ("redis://r/0", Path("/somewhere"))
    monkeypatch.setenv("STOCKFLOW_WORKERS", "0")
    with pytest.raises(ValidationError):
        JobSettings()
