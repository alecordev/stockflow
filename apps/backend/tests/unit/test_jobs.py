"""Both runners with the store, the process pool and Celery mocked."""

import multiprocessing
import time
from concurrent.futures import Future, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from unittest.mock import create_autospec

import pytest
import redis
from celery import Celery
from kombu.exceptions import OperationalError

from stockflow_api import jobs
from stockflow_api.jobs import CeleryRunner, LocalRunner, QueueUnavailable
from stockflow_api.settings import Settings
from stockflow_jobs import Store
from stockflow_jobs.queue import QUEUE, RUN_TASK


@pytest.fixture
def store(tmp_path):
    mock = create_autospec(Store, instance=True)
    mock.folder = tmp_path
    return mock


@pytest.fixture
def pools(monkeypatch):
    """Every pool that the runner creates, newest last."""
    made = []

    def make(*args, **kwargs):
        made.append(create_autospec(ProcessPoolExecutor, instance=True))
        made[-1].made_with = args, kwargs
        made[-1].submit.side_effect = lambda *_: Future()
        return made[-1]

    monkeypatch.setattr(jobs, "ProcessPoolExecutor", make)
    return made


@pytest.fixture
def local(store, pools):
    return LocalRunner(store, Settings(workers=2, run_timeout_seconds=9))


def settle(runner):
    """Wait until the runner has dealt with everything that finished."""
    for _ in range(3):  # dealing with one end may cause another
        runner._reports.submit(lambda: None).result(10)


@pytest.fixture
def app():
    return create_autospec(Celery, instance=True)


@pytest.fixture
def client():
    mock = create_autospec(redis.Redis, instance=True)
    mock.llen.return_value = 0
    return mock


def test_local_starts_its_processes_early_and_submits(local, pools, store):
    (size, context), options = pools[0].made_with
    assert (size, context.get_start_method()) == (2, "spawn")
    assert options == {"initializer": jobs.warm_up}, "without it, processes outlive the API"
    assert [call.args for call in pools[0].submit.call_args_list] == [(jobs.ready,)] * 2
    local.submit("r")
    pools[0].submit.assert_called_with(jobs.execute, "r", str(store.folder), 9)


def test_local_replaces_a_broken_pool(local, pools):
    pools[0].submit.side_effect = BrokenProcessPool()
    local.submit("r")
    assert len(pools) == 2
    assert pools[1].submit.call_args.args[:2] == (jobs.execute, "r")


def test_local_reports_a_process_that_died(local, pools, store):
    future = Future()
    pools[0].submit.side_effect = lambda *_: future
    local.submit("r")
    future.set_exception(BrokenProcessPool())
    settle(local)
    store.finish_run.assert_called_once_with("r", "failed", "Failed", "the worker process stopped")


def test_runs_that_waited_get_one_more_chance_when_a_pool_breaks(local, pools, store):
    store.run.return_value = {"status": "queued"}
    futures = []

    def accept(*_):
        futures.append(Future())
        return futures[-1]

    pools[0].submit.side_effect = accept
    local.submit("r")
    futures[0].set_exception(BrokenProcessPool())
    settle(local)
    assert len(futures) == 2
    store.finish_run.assert_not_called()
    futures[1].set_exception(BrokenProcessPool())
    settle(local)
    assert len(futures) == 2, "the run itself may be the reason"
    store.finish_run.assert_called_once_with("r", "failed", "Failed", "the worker process stopped")


def test_processes_are_replaced_after_much_work_but_never_during_a_run(local, pools):
    futures = []

    def accept(*_):
        futures.append(Future())
        return futures[-1]

    pools[0].submit.side_effect = accept
    limit = jobs.RUNS_PER_PROCESS * 2
    for number in range(limit):
        local.submit(f"r{number}")
    for future in futures[1:]:
        future.set_result(None)
    settle(local)
    local.maintain()
    assert len(pools) == 1, "one run is active"
    futures[0].set_result(None)
    settle(local)
    local.maintain()
    assert len(pools) == 2
    pools[0].shutdown.assert_called_once_with(wait=False)
    local.maintain()
    assert len(pools) == 2, "the count begins again"
    local.submit("next")
    assert pools[1].submit.call_args.args[1] == "next"


def sleeper(seconds):
    context = multiprocessing.get_context("spawn")
    process = context.Process(target=time.sleep, args=(seconds,), daemon=True)
    process.start()
    return process


def test_processes_that_do_not_end_in_time_are_killed():
    quick, stuck = sleeper(0), sleeper(60)
    quick.join(20)
    jobs._end([quick, stuck], 0.2)
    stuck.join(10)
    assert quick.exitcode == 0
    assert stuck.exitcode not in (0, None)


def test_no_pool_is_made_and_no_run_fails_while_closing(local, pools, store):
    store.run.return_value = {"status": "queued"}
    store.active_runs.return_value = []
    future = Future()
    pools[0].submit.side_effect = lambda *_: future
    local.submit("r")
    pools[0].shutdown.side_effect = lambda **_: future.set_exception(BrokenProcessPool())
    local.close()
    store.finish_run.assert_not_called()  # `close` records them as cancelled
    with pytest.raises(QueueUnavailable):
        local.submit("late")
    assert len(pools) == 1


def test_local_fails_interrupted_runs_at_start_and_cancels_at_shutdown(local, pools, store):
    store.active_runs.return_value = ["r"]
    local.start()
    assert store.finish_run.call_args.args[:2] == ("r", "failed")
    local.maintain()
    local.close()
    store.request_cancel.assert_called_once_with("r")
    pools[0].shutdown.assert_called_once_with(wait=False, cancel_futures=True)
    assert store.finish_run.call_args.args[:2] == ("r", "cancelled")


def test_celery_sends_only_the_id(store, app, client):
    CeleryRunner(store, app, client).submit("r")
    app.send_task.assert_called_once_with(RUN_TASK, ["r"], task_id="r")


def test_celery_sends_waiting_runs_again_at_start(store, app, client):
    store.active_runs.side_effect = lambda *statuses: ["a", "b"] if statuses == ("queued",) else []
    CeleryRunner(store, app, client).start()
    assert [call.args[1] for call in app.send_task.call_args_list] == [["a"], ["b"]]


def test_celery_without_redis(store, app, client):
    app.send_task.side_effect = OperationalError("refused")
    store.active_runs.return_value = ["a", "b"]
    runner = CeleryRunner(store, app, client)
    with pytest.raises(QueueUnavailable, match="refused"):
        runner.submit("r")
    runner.start()  # the API starts anyway
    assert app.send_task.call_count == 2, "no point in trying the second waiting run"


def test_celery_fails_abandoned_runs_and_leaves_the_others_at_shutdown(store, app, client):
    store.fail_abandoned.return_value = ["r"]
    store.waiting_runs.return_value = []
    runner = CeleryRunner(store, app, client)
    runner.maintain()
    store.fail_abandoned.assert_called_once_with(jobs.SILENT_SECONDS)
    runner.close()
    store.request_cancel.assert_not_called()
    app.close.assert_called_once_with()


def test_celery_sends_lost_runs_again(store, app, client):
    store.fail_abandoned.return_value = []
    store.waiting_runs.return_value = ["a", "b"]
    runner = CeleryRunner(store, app, client)
    client.llen.return_value = 2
    runner.maintain()
    app.send_task.assert_not_called()  # they wait in the queue
    client.llen.return_value = 0  # somebody emptied Redis
    runner.maintain()
    client.llen.assert_called_with(QUEUE)
    store.waiting_runs.assert_called_with(jobs.LOST_SECONDS)
    assert [call.args[1] for call in app.send_task.call_args_list] == [["a"], ["b"]]


def test_no_worker_is_given_up_right_after_the_computer_slept(store, app, client, monkeypatch):
    store.fail_abandoned.return_value = store.waiting_runs.return_value = []
    runner = CeleryRunner(store, app, client)
    later = time.time() + 3600
    monkeypatch.setattr(jobs.time, "time", lambda: later)
    runner.maintain()
    store.fail_abandoned.assert_not_called()
    runner.maintain()
    store.fail_abandoned.assert_called_once()
