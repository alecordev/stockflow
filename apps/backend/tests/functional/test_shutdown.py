"""No process and no active run may remain when the platform ends, politely or not."""

import subprocess
import sys
import threading
import time

import httpx
import psutil
import pytest

from .helpers import SLOW, create, start, wait

pytestmark = pytest.mark.xdist_group("recovery")


def family(process):
    return psutil.Process(process.pid).children(recursive=True)


def workers(stack):
    """The processes of the pool; on Windows, Python itself is a child of a small starter."""
    return [p for p in family(stack.processes["api"]) if "spawn_main" in " ".join(p.cmdline())]


def busy(stack, client):
    """A run in progress, and a page that follows it."""
    run = start(client, model_id=create(client, SLOW)["id"])
    wait(client, run["id"], until=("running",))
    following = threading.Event()

    def follow():
        address = f"{stack.url}/api/v1/runs/{run['id']}/events"
        try:
            with httpx.stream("GET", address, timeout=60) as events:
                for _ in events.iter_lines():
                    following.set()
        except httpx.HTTPError:
            pass  # the server went away

    threading.Thread(target=follow, daemon=True).start()
    assert following.wait(20)
    return run["id"]


def test_a_polite_end_cancels_runs_and_leaves_no_process(lone_stack):
    with httpx.Client(base_url=f"{lone_stack.url}/api/v1", timeout=30) as client:
        run = busy(lone_stack, client)
        children = family(lone_stack.processes["api"])
        assert len(workers(lone_stack)) == 2
        lone_stack.ask_to_stop("api", seconds=25)
        assert psutil.wait_procs(children, timeout=5)[1] == []
        lone_stack.start("api")
        found = client.get(f"runs/{run}").json()
        assert (found["status"], found["error"]) == ("cancelled", None)


def test_a_killed_api_takes_its_processes_with_it(lone_stack):
    with httpx.Client(base_url=f"{lone_stack.url}/api/v1", timeout=30) as client:
        run = busy(lone_stack, client)
        children = family(lone_stack.processes["api"])
        lone_stack.processes.pop("api").kill()
        assert psutil.wait_procs(children, timeout=15)[1] == []
        lone_stack.start("api")
        found = client.get(f"runs/{run}").json()
        assert found["status"] == "failed"
        assert "restart" in found["error"]


def test_a_run_whose_process_dies_fails_and_the_next_one_works(lone_stack):
    with httpx.Client(base_url=f"{lone_stack.url}/api/v1", timeout=30) as client:
        run = busy(lone_stack, client)
        for worker in workers(lone_stack):
            worker.kill()
        assert wait(client, run)["status"] == "failed"
        again = start(client, model_id=create(client)["id"])
        assert wait(client, again["id"])["status"] == "succeeded"


def test_runs_that_waited_survive_the_death_of_a_process(lone_stack):
    """The pool then breaks for all, and once this blocked every run until a restart."""
    with httpx.Client(base_url=f"{lone_stack.url}/api/v1", timeout=30) as client:
        run = busy(lone_stack, client)
        slow, quick = create(client, SLOW)["id"], create(client)["id"]
        other = start(client, model_id=slow)["id"]
        wait(client, other, until=("running",))
        waiting = [start(client, model_id=quick)["id"] for _ in range(4)]
        workers(lone_stack)[0].kill()
        assert [wait(client, r)["status"] for r in (run, other)] == ["failed"] * 2
        assert [wait(client, r)["status"] for r in waiting] == ["succeeded"] * 4


@pytest.mark.skipif(sys.platform == "win32", reason="Celery has no process pool on Windows")
def test_a_killed_worker_takes_its_processes_with_it(own_stack):
    own_stack.start("worker")
    with httpx.Client(base_url=f"{own_stack.url}/api/v1", timeout=30) as client:
        busy(own_stack, client)
        worker = own_stack.processes.pop("worker")
        children = family(worker)
        assert children
        worker.kill()
        assert psutil.wait_procs(children, timeout=15)[1] == []


@pytest.mark.skipif(sys.platform == "win32", reason="Celery has no process pool on Windows")
def test_a_worker_finishes_its_run_before_a_polite_end(own_stack):
    own_stack.start("worker")
    with httpx.Client(base_url=f"{own_stack.url}/api/v1", timeout=30) as client:
        run = busy(own_stack, client)
        children = family(own_stack.processes["worker"])
        worker = own_stack.processes["worker"]
        worker.terminate()
        time.sleep(1)
        client.post(f"runs/{run}/cancel")
        try:
            worker.wait(30)
        except subprocess.TimeoutExpired:
            pytest.fail("the worker did not end")
        assert psutil.wait_procs(children, timeout=5)[1] == []
        assert client.get(f"runs/{run}").json()["status"] == "cancelled"
