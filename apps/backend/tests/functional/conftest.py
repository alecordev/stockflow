"""Real processes for the functional tests, which only use HTTP.

By default the tests run twice against servers started here: "local" is the API alone, "queue" is
the API, a Celery worker and Redis. Redis is an imitation (fakeredis over TCP) unless
STOCKFLOW_TEST_REDIS_URL names a real, empty one. With STOCKFLOW_TEST_URL they run once, against a
deployment that is already there, for example http://localhost:8000.
"""

import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from fakeredis import TcpFakeServer

EXTERNAL = os.environ.get("STOCKFLOW_TEST_URL")
REDIS = os.environ.get("STOCKFLOW_TEST_REDIS_URL")
ROOT = Path(__file__).parents[4]
API = "from stockflow_api.main import serve; serve()"
WORKER = "from stockflow_worker.main import main; main()"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Stack:
    """An API, and optionally a worker, that tests can stop and start."""

    def __init__(self, folder, queue):
        self.folder, self.port, self.processes = folder, free_port(), {}
        self.url = f"http://127.0.0.1:{self.port}"
        self.environment = {
            **{k: v for k, v in os.environ.items() if not k.startswith("STOCKFLOW_")},
            "STOCKFLOW_DATA_DIR": str(folder / "data"),
            "STOCKFLOW_EXAMPLES_DIR": str(ROOT / "examples"),
            "STOCKFLOW_PORT": str(self.port),
            "STOCKFLOW_WORKERS": "2",
        }
        if queue:
            url = REDIS
            if url is None:
                self.redis_port = free_port()
                self.start_redis()
                url = f"redis://127.0.0.1:{self.redis_port}/0"
            self.environment["STOCKFLOW_REDIS_URL"] = url

    def start_redis(self):
        self.redis = TcpFakeServer(("127.0.0.1", self.redis_port), server_type="redis")
        self.redis.daemon_threads = True
        threading.Thread(target=self.redis.serve_forever, daemon=True).start()

    def start(self, name, before=""):
        """``before`` is Python that runs first, for example to shorten a time limit."""
        code = before + {"api": API, "worker": WORKER}[name]
        with (self.folder / f"{name}.log").open("ab") as log:
            self.processes[name] = subprocess.Popen(
                [sys.executable, "-c", code], env=self.environment, stdout=log, stderr=log,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )  # fmt: skip
        if name == "api":
            self.wait_until_healthy()

    def wait_until_healthy(self):
        for _ in range(300):
            try:
                if httpx.get(f"{self.url}/api/v1/health").status_code == 200:
                    return
            except httpx.TransportError:
                time.sleep(0.1)
        raise AssertionError((self.folder / "api.log").read_text(errors="replace"))

    def stop(self, name):
        process = self.processes.pop(name)
        process.terminate()
        process.wait(20)

    def ask_to_stop(self, name, seconds):
        """What Ctrl+C in a terminal and "docker stop" do. ``terminate`` on Windows only kills."""
        process = self.processes.pop(name)
        process.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM))
        try:
            return process.wait(seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(20)
            raise

    def close(self):
        for name in list(self.processes):
            self.stop(name)


def kinds():
    if EXTERNAL:
        return ["external"]
    # One group per kind: with "-n 2 --dist loadgroup" both run at the same time.
    return [pytest.param(k, marks=pytest.mark.xdist_group(k)) for k in ("local", "queue")]


@pytest.fixture(scope="session", params=kinds())
def base_url(request, tmp_path_factory):
    if request.param == "external":
        yield EXTERNAL.rstrip("/")
        return
    stack = Stack(tmp_path_factory.mktemp(request.param), request.param == "queue")
    try:
        stack.start("api")
        if request.param == "queue":
            stack.start("worker")
        yield stack.url
    finally:
        stack.close()


@pytest.fixture(scope="session")
def client(base_url):
    with httpx.Client(base_url=f"{base_url}/api/v1", timeout=60) as client:
        yield client


@pytest.fixture
def lone_stack(tmp_path):
    """An API that executes runs itself, for tests that end it."""
    if EXTERNAL:
        pytest.skip("this test must control the processes")
    stack = Stack(tmp_path, queue=False)
    try:
        stack.start("api")
        yield stack
    finally:
        stack.close()


@pytest.fixture
def own_stack(tmp_path):
    """A stack with a queue for tests that stop parts of it. The worker is not started."""
    if EXTERNAL:
        pytest.skip("this test must control the processes")
    if REDIS:
        pytest.skip("a shared Redis would mix two stacks")
    stack = Stack(tmp_path, queue=True)
    try:
        stack.start("api")
        yield stack
    finally:
        stack.close()
