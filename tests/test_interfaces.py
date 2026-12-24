"""The public interfaces of all Python packages, and the documents that describe them.

``signatures.json`` is a snapshot. A failure means that an interface changed: if that was intended,
adapt its callers, tests and documentation, then write a new snapshot with
``UPDATE_SIGNATURES=1 uv run pytest tests``.
"""

import dataclasses
import importlib
import inspect
import json
import os
import pkgutil
import re
from pathlib import Path

import pytest
from pydantic import BaseModel

from stockflow_api.cache import Cache, NoCache, RedisCache
from stockflow_api.jobs import CeleryRunner, LocalRunner, Runner
from stockflow_api.main import create_app
from stockflow_api.settings import Settings

ROOT = Path(__file__).parents[1]
SNAPSHOT = Path(__file__).with_name("signatures.json")
PACKAGES = ("stockflow", "stockflow_jobs", "stockflow_api", "stockflow_worker")


def plain(text):
    """Without memory addresses and the name of the platform."""
    return re.sub(r"(Windows|Posix)Path\(", "Path(", re.sub(r" at 0x[0-9a-fA-F]+", "", text))


def signature(item):
    return plain(str(inspect.signature(item)))


def describe(item):
    if not inspect.isclass(item):
        return signature(item)
    if issubclass(item, BaseModel):
        return {name: plain(str(field.annotation)) for name, field in item.model_fields.items()}
    members = {
        name: signature(member)
        for name, member in vars(item).items()
        if inspect.isfunction(member) and (not name.startswith("_") or name == "__init__")
    }
    if dataclasses.is_dataclass(item):
        members["__init__"] = signature(item)
    return members


def public_interfaces():
    found = {}
    for package in PACKAGES:
        root = importlib.import_module(package)
        names = [package] + [f"{package}.{m.name}" for m in pkgutil.iter_modules(root.__path__)]
        for module in map(importlib.import_module, names):
            for name, item in vars(module).items():
                own = getattr(item, "__module__", None) == module.__name__
                item = inspect.unwrap(item) if callable(item) else item
                if own and not name.startswith("_") and (
                    inspect.isclass(item) or inspect.isfunction(item)
                ):  # fmt: skip
                    found[f"{module.__name__}.{name}"] = describe(item)
    return dict(sorted(found.items()))


def test_signatures_are_the_recorded_ones():
    current = json.loads(json.dumps(public_interfaces()))
    if os.environ.get("UPDATE_SIGNATURES"):
        text = json.dumps(current, indent=1, ensure_ascii=False)
        SNAPSHOT.write_text(text + "\n", encoding="utf-8", newline="\n")
    recorded = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    changed = {n for n in current.keys() | recorded.keys() if current.get(n) != recorded.get(n)}
    assert not changed, "changed interfaces; see the top of this file"


@pytest.mark.parametrize(
    ("protocol", "implementation"),
    [(Runner, LocalRunner), (Runner, CeleryRunner), (Cache, NoCache), (Cache, RedisCache)],
)
def test_implementations_match_their_protocol(protocol, implementation):
    for name, method in vars(protocol).items():
        if inspect.isfunction(method) and not name.startswith("_"):
            assert signature(getattr(implementation, name)) == signature(method), name


def test_the_api_document_lists_every_route():
    paths = create_app(Settings(redis_url=None)).openapi()["paths"]
    served = {(method.upper(), path) for path, item in paths.items() for method in item}
    text = (ROOT / "apps/backend/docs/api.md").read_text(encoding="utf-8")
    documented = set()
    for method, path in re.findall(r"^\| (GET|POST|PUT|DELETE) \| `([^`]+)`", text, re.MULTILINE):
        path = re.sub(r"\{(png|csv)[^}]*\}", "{format}", path)
        path = re.sub(r"^/stories/\{id\}", "/stories/{story_id}", path)
        path = re.sub(r"^/(models|runs)/\{id\}", lambda m: f"/{m[1]}/{{{m[1][:-1]}_id}}", path)
        documented.add((method, f"/api/v1{path}"))
    assert documented == served


def test_the_api_document_names_codes_and_queries():
    """The success code when it is not 200, and every parameter of the query."""
    text = (ROOT / "apps/backend/docs/api.md").read_text(encoding="utf-8")
    rows = {}
    for line in text.splitlines():
        if found := re.match(r"\| (GET|POST|PUT|DELETE) \| `([^`]+)`", line):
            path = re.sub(r"\{[^}]*\}", "{}", found[2])
            rows.setdefault((found[1].lower(), path), []).append(line)
    paths = create_app(Settings(redis_url=None)).openapi()["paths"]
    missing = []
    for path, item in paths.items():
        for method, operation in item.items():
            short = re.sub(r"\{[^}]*\}", "{}", path.removeprefix("/api/v1"))
            row = " ".join(rows[method, short])
            wanted = [p["name"] for p in operation.get("parameters", []) if p["in"] == "query"]
            wanted += [c for c in operation["responses"] if c in ("201", "202", "204")]
            missing += [(method, path, w) for w in wanted if not re.search(rf"\b{w}\b", row)]
    assert missing == []
