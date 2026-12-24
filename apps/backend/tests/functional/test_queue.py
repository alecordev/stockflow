"""What separate workers are for: parts of the system stop and start without losing runs."""

import shutil
import time

import httpx
import pytest
import redis

from .helpers import SLOW, SOURCE, create, start, wait

pytestmark = pytest.mark.xdist_group("recovery")


def test_runs_wait_for_a_worker_and_survive_an_api_restart(own_stack):
    with httpx.Client(base_url=f"{own_stack.url}/api/v1", timeout=30) as client:
        assert client.get("ready").json()["queue"] == "celery"
        waiting = start(client, model_id=create(client, SOURCE)["id"])
        cancelled = start(client, model_id=create(client, SOURCE)["id"])
        client.post(f"runs/{cancelled['id']}/cancel")
        assert client.get(f"runs/{waiting['id']}").json()["status"] == "queued"
        assert client.get(f"runs/{cancelled['id']}").json()["status"] == "cancelled"

        own_stack.stop("api")
        own_stack.start("api")  # sends the waiting run a second time
        own_stack.start("worker")
        assert wait(client, waiting["id"])["status"] == "succeeded"
        assert client.get(f"runs/{cancelled['id']}").json()["status"] == "cancelled"

        slow = start(client, model_id=create(client, SLOW)["id"])
        wait(client, slow["id"], until=("running",))
        own_stack.stop("api")
        own_stack.start("api")
        assert client.get(f"runs/{slow['id']}").json()["status"] == "running"
        client.post(f"runs/{slow['id']}/cancel")
        assert wait(client, slow["id"])["status"] == "cancelled"


def test_without_redis_the_api_explains_and_recovers(own_stack):
    with httpx.Client(base_url=f"{own_stack.url}/api/v1", timeout=30) as client:
        model = create(client, SOURCE)
        own_stack.redis.shutdown()
        own_stack.redis.server_close()
        assert client.get("health").status_code == 200
        assert client.get("models").status_code == 200
        body = {"model_id": model["id"]}
        # The open connection may take one last message; a new one is refused.
        replies = [client.post("runs", json=body).status_code for _ in range(2)]
        assert replies[-1] == 503, replies

        own_stack.start_redis()
        own_stack.start("worker")
        deadline = time.monotonic() + 30
        while (answer := client.post("runs", json=body)).status_code == 503:
            assert time.monotonic() < deadline
            time.sleep(0.5)
        assert wait(client, answer.json()["id"])["status"] == "succeeded"


# The limits are for real machines; a test cannot wait that long.
IMPATIENT = """
from stockflow_api import jobs, main
main._MAINTENANCE_SECONDS, jobs.LOST_SECONDS, jobs.SILENT_SECONDS = 0.5, 1, 6
"""


def test_runs_survive_an_emptied_redis(own_stack):
    own_stack.stop("api")
    own_stack.start("api", IMPATIENT)
    with httpx.Client(base_url=f"{own_stack.url}/api/v1", timeout=30) as client:
        run = start(client, model_id=create(client, SOURCE)["id"])
        redis.Redis(port=own_stack.redis_port).flushall()
        own_stack.start("worker")
        assert wait(client, run["id"])["status"] == "succeeded"


def test_a_lost_worker_fails_its_run_and_another_goes_on(own_stack):
    own_stack.stop("api")
    own_stack.start("api", IMPATIENT)
    beat = "from stockflow_jobs import execution; execution.HEARTBEAT_SECONDS = 0.5\n"
    own_stack.start("worker", beat)
    with httpx.Client(base_url=f"{own_stack.url}/api/v1", timeout=30) as client:
        run = start(client, model_id=create(client, SLOW)["id"])
        wait(client, run["id"], until=("running",))
        own_stack.processes.pop("worker").kill()
        lost = wait(client, run["id"])
        assert (lost["status"], lost["error"]) == ("failed", "the worker stopped responding")
        own_stack.start("worker", beat)
        again = start(client, model_id=create(client, SOURCE)["id"])
        assert wait(client, again["id"])["status"] == "succeeded"


def test_limits_and_strangers_over_http(own_stack):
    own_stack.stop("api")
    own_stack.environment["STOCKFLOW_MAX_QUEUED_RUNS"] = "1"
    own_stack.start("api")
    with httpx.Client(base_url=f"{own_stack.url}/api/v1", timeout=30) as client:
        body = {"model_id": create(client, SOURCE)["id"]}
        assert client.post("runs", json=body).status_code == 202
        assert client.post("runs", json=body).status_code == 429
        assert client.get("models", headers={"Host": "evil.example.org"}).status_code == 403
        foreign = {"Origin": "http://evil.example.org"}
        assert client.post("runs", json=body, headers=foreign).status_code == 403
        live = {"source": SLOW, "format": "yaml"}
        assert client.post("models/live", json=live).status_code == 413


def test_a_result_whose_files_are_gone(lone_stack):
    with httpx.Client(base_url=f"{lone_stack.url}/api/v1", timeout=60) as client:
        run = start(client, model_id=create(client, SOURCE)["id"])
        assert wait(client, run["id"])["status"] == "succeeded"
        shutil.rmtree(lone_stack.folder / "data" / "runs" / run["id"])
        assert client.get(f"runs/{run['id']}/results").status_code == 410
