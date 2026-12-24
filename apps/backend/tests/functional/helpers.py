"""Steps shared by the functional tests."""

import time

SOURCE = """\
# A comment that must survive duplication.
name: tank
title: Tank
time: {stop: 20, step: 0.5, unit: minute}
constants:
  inflow_rate: 5
  outflow_fraction: {value: 0.1, range: [0, 1]}
stocks:
  water: {initial: 0, inflows: [filling], outflows: [draining], unit: liter}
flows:
  filling: inflow_rate
  draining: outflow_fraction * water
scenarios:
  leak: {title: Leak, set: {outflow_fraction: 0.5}}
"""
# A million steps of many agents: long enough to cancel, even as machine code.
SLOW = (
    SOURCE.replace("stop: 20, step: 0.5", "stop: 100000, step: 0.1, save_step: 100")
    + "agents: {person: {count: 2000, states: [well, ill], initial_state: well, "
    + "transitions: [{from: well, to: ill, rate: 0.1}, {from: ill, to: well, rate: 0.1}]}}\n"
)


def create(client, source=SOURCE):
    response = client.post("models", json={"source": source, "format": "yaml"})
    assert response.status_code == 201, response.text
    return response.json()


def start(client, **body):
    response = client.post("runs", json=body)
    assert response.status_code == 202, response.text
    return response.json()


def wait(client, run_id, until=("succeeded", "failed", "cancelled"), seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        run = client.get(f"runs/{run_id}").json()
        if run["status"] in until:
            return run
        time.sleep(0.05)
    raise AssertionError(f"run is still {run['status']}")
