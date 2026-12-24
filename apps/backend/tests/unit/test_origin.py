"""Requests that a website could make a visitor's browser send."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from stockflow_api.origin import OriginGuard

ALLOWED = ["models.example.org"]
FRIENDS = ["https://friend.example"]


@pytest.fixture
def client():
    app = FastAPI()
    app.add_middleware(OriginGuard, hosts=ALLOWED, origins=FRIENDS)
    app.add_api_route("/x", lambda: "done", methods=["GET", "POST"])
    return TestClient(app)


@pytest.mark.parametrize(
    "host",
    [
        "localhost:3000",
        "127.0.0.1:8000",
        "[::1]:8000",
        "192.168.1.5",
        "backend:8000",
        "nas",
        "app.localhost",
        "host.docker.internal:8000",
        "models.example.org",
        "MODELS.example.org.",
    ],
)
def test_own_names_are_accepted(client, host):
    assert client.get("/x", headers={"host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1.evil.example:3000", "", "[", "a b.c"])
def test_a_foreign_name_is_refused_even_for_reading(client, host):
    assert client.get("/x", headers={"host": host}).status_code == 403


def test_the_name_seen_by_the_frontend_counts_too(client):
    headers = {"host": "backend:8000", "x-forwarded-host": "evil.example:3000"}
    answer = client.get("/x", headers=headers)
    assert answer.status_code == 403
    assert "STOCKFLOW_ALLOWED_HOSTS" in answer.json()["detail"]


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({}, 200),  # scripts send neither
        ({"sec-fetch-site": "same-origin", "origin": "http://localhost:3000"}, 200),
        ({"sec-fetch-site": "none"}, 200),
        ({"sec-fetch-site": "cross-site", "origin": "https://evil.example"}, 403),
        ({"sec-fetch-site": "cross-site", "origin": "null"}, 403),
        ({"sec-fetch-site": "cross-site", "origin": "https://friend.example"}, 200),
        ({"origin": "https://evil.example"}, 403),
        ({"origin": "null"}, 403),
        ({"origin": "http://localhost:3000", "x-forwarded-host": "localhost:3000"}, 200),
    ],
)
def test_changes_from_other_websites_are_refused(client, headers, status):
    headers = {"host": "localhost:8000", **headers}
    assert client.post("/x", headers=headers).status_code == status
    if "x-forwarded-host" not in headers:
        assert client.get("/x", headers=headers).status_code == 200
