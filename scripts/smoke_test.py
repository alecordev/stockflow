"""Check a running platform from outside: ``python scripts/smoke_test.py http://localhost:3000``.

Uses only the standard library. Creates one model with its runs and a story, and deletes them again.
Ends with status 1 at the first thing that does not work.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

SOURCE = """\
name: smoke-test
title: Smoke test
time: {stop: 10, step: 0.5}
constants: {inflow: 5, share: {value: 0.1, range: [0, 1]}}
stocks: {water: {initial: 0, inflows: [filling], outflows: [draining]}}
flows: {filling: inflow, draining: share * water}
scenarios: {leak: {set: {share: 0.5}}}
data: {seen: {times: [2, 4, 6, 8], values: [9, 16.5, 22, 27.5]}}
"""


class Client:
    def __init__(self, base: str) -> None:
        self.base = f"{base.rstrip('/')}/api/v1"

    def __call__(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        headers = {"content-type": "application/json"} if data else {}
        request = urllib.request.Request(self.base + path, data, headers, method=method)
        with urllib.request.urlopen(request, timeout=180) as response:
            content = response.read()
            if content and "json" in response.headers.get("content-type", ""):
                return json.loads(content)
            return content

    def run(self, **body: Any) -> dict[str, Any]:
        run = self("POST", "/runs", body)
        for _ in range(240):
            run = self("GET", f"/runs/{run['id']}")
            if run["status"] in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(0.5)
        assert run["status"] == "succeeded", f"{run['kind']}: {run['status']}, {run['error']}"
        return dict(run)


def check(base: str, queue: str | None, documents: bool = False) -> None:
    call = Client(base)
    ready = call("GET", "/ready")
    assert ready["ready"], ready
    assert queue in (None, ready["queue"]), f"the queue is {ready['queue']}, not {queue}"
    print("ready:", ready)
    examples = [m for m in call("GET", "/models") if m["builtin"]]
    assert examples, "no examples were found"
    print(len(examples), "examples")

    document = {"source": SOURCE, "format": "yaml"}
    model = call("POST", "/models", document)
    story = None
    try:
        run = call.run(model_id=model["id"], scenarios=["base", "leak"])
        water = call("GET", f"/runs/{run['id']}/results")["datasets"][0]["series"]["water"]
        assert abs(water[-1] - 50 * (1 - 0.95**20)) < 1e-9, water[-1]
        assert call("GET", f"/runs/{run['id']}/charts/chart-1.png")[:4] == b"\x89PNG"
        assert b"Smoke test" in call("GET", f"/runs/{run['id']}/report.html")
        written = [f for f in ready["documents"] if f in ("pdf", "docx")]
        for name, start in (("pdf", b"%PDF"), ("docx", b"PK")):
            if name in written:
                found = call("GET", f"/runs/{run['id']}/report.{name}")
                assert found.startswith(start), found[:100]
        assert not documents or len(written) == 2, f"documents: {written}, not PDF and Word"
        print("simulation, chart and reports:", ", ".join(["html", *written]))
        calibration = {
            "observations": [{"variable": "water", "data": "seen"}],
            "parameters": {"share": {"min": 0, "max": 1}},
            "samples": 400,
        }
        call.run(model_id=model["id"], kind="calibrate", calibration=calibration)
        call.run(model_id="example-clinic")
        print("calibration, and a model with queues")
        live = call("POST", "/models/live", document)
        assert live["datasets"][0]["series"]["water"] == water
        blocks = [
            {"kind": "text", "markdown": "The tank *fills*."},
            {"kind": "chart", "run_id": run["id"], "variables": ["water"]},
        ]
        story = call("POST", "/stories", {"title": "Smoke test", "blocks": blocks})
        assert b"Smoke test" in call("GET", f"/stories/{story['id']}/export.html")
        print("live simulation and story")
    finally:
        if story:
            call("DELETE", f"/stories/{story['id']}")
        call("DELETE", f"/models/{model['id']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check a running platform from outside.")
    parser.add_argument("base", nargs="?", default="http://localhost:3000")
    parser.add_argument("--queue", choices=["local", "celery"], help="which queue must be used")
    parser.add_argument("--documents", action="store_true", help="PDF and Word must work")
    options = parser.parse_args()
    try:
        check(options.base, options.queue, options.documents)
    except urllib.error.HTTPError as error:
        print("FAILED:", error.url, error.code, error.read()[:500].decode(errors="replace"))
        return 1
    except (AssertionError, OSError) as error:
        print("FAILED:", error)
        return 1
    print("everything works")
    return 0


if __name__ == "__main__":
    sys.exit(main())
