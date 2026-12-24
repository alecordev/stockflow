"""Processes of a pool end when their parent is killed, which no mock can show."""

import socket
import subprocess
import sys

PARENT = """
import multiprocessing, socket, sys, time
from concurrent.futures import ProcessPoolExecutor
from stockflow_jobs.execution import warm_up

def work(port):
    line = socket.create_connection(("127.0.0.1", port))
    line.sendall(b"!")
    time.sleep(600)

if __name__ == "__main__":
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(1, context, initializer=warm_up) as pool:
        pool.submit(work, int(sys.argv[1])).result()
"""


def test_a_worker_ends_with_a_killed_parent(tmp_path):
    script = tmp_path / "parent.py"
    script.write_text(PARENT, encoding="utf-8")
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(60)
        parent = subprocess.Popen([sys.executable, str(script), str(server.getsockname()[1])])
        try:
            line, _ = server.accept()
        finally:
            parent.kill()
            parent.wait(20)
    with line:
        line.settimeout(15)
        assert line.recv(1) == b"!"
        try:
            rest = line.recv(1)  # returns when the system closes the connection of the worker
        except ConnectionResetError:
            rest = b""
        assert rest == b""
