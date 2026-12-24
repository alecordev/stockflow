"""Requests that are too large."""

import pytest
from fastapi import FastAPI, Request, UploadFile
from fastapi.testclient import TestClient
from pydantic import BaseModel

from stockflow_api.limits import BodyLimit


class Body(BaseModel):
    text: str


@pytest.fixture
def client():
    app = FastAPI()
    app.add_middleware(BodyLimit, limit=1000)

    @app.post("/raw")
    async def raw(request: Request):
        return len(await request.body())

    @app.post("/json")
    def document(body: Body):
        return len(body.text)

    @app.post("/file")
    def upload(file: UploadFile):
        return len(file.file.read())

    return TestClient(app)


def pieces(count):
    for _ in range(count):
        yield b"x" * 100


def test_the_announced_length_is_checked_first(client):
    assert client.post("/raw", content=b"x" * 1000).json() == 1000
    answer = client.post("/raw", content=b"x" * 1001)
    assert answer.status_code == 413
    assert "1,000 bytes" in answer.json()["detail"]


def test_without_a_length_the_bytes_are_counted(client):
    assert client.post("/raw", content=pieces(10)).json() == 1000
    assert client.post("/raw", content=pieces(11)).status_code == 413


@pytest.mark.parametrize("path", ["/json", "/file"])
def test_documents_and_files_in_pieces(client, path):
    kind = "application/json" if path == "/json" else "multipart/form-data; boundary=b"
    start = (
        b'{"text": "'
        if path == "/json"
        else (b'--b\r\nContent-Disposition: form-data; name="file"; filename="a"\r\n\r\n')
    )

    def body():
        yield start
        yield from pieces(20)

    assert client.post(path, content=body(), headers={"content-type": kind}).status_code == 413
