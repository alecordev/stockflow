"""Model documents: parsing, summaries and copies."""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from typing import Any

from stockflow import symbolic
from stockflow.compiler import CompiledModel, compile_model
from stockflow.errors import ModelError
from stockflow.graph import build_graph
from stockflow.loader import SUFFIXES, dumps, loads, to_dict
from stockflow.schema import Model
from stockflow.simulate import override_time
from stockflow_jobs import Store

from .limits import LIVE
from .schemas import Format


@lru_cache(maxsize=64)
def compiled(source: str, format: Format) -> CompiledModel:
    """Parsed and checked model. Cached by content; treat the result as read-only."""
    return compile_model(loads(source, format))


def executed(run: dict[str, Any]) -> CompiledModel:
    """The model as a run used it, with the time settings of the run."""
    changed = run["request"].get("time")
    if not changed:
        return compiled(run["source"], run["format"])
    return _with_time(run["source"], run["format"], json.dumps(changed, sort_keys=True))


@lru_cache(maxsize=16)
def _with_time(source: str, format: Format, changed: str) -> CompiledModel:
    model = compiled(source, format).source
    time = override_time(model.time, json.loads(changed))
    return compile_model(model.model_copy(update={"time": time}))


def detail(row: dict[str, Any]) -> dict[str, Any]:
    """A row with the content of its document.

    A newer version may refuse a text that an older one accepted. Its owner must still be able to
    read and repair it.
    """
    try:
        definition, problems = to_dict(compiled(row["source"], row["format"]).source), []
    except ModelError as error:
        definition, problems = {}, [asdict(issue) for issue in error.issues]
    return {**row, "definition": definition, "problems": problems}


@lru_cache(maxsize=64)
def graph(source: str, format: Format) -> dict[str, Any]:
    with LIVE:
        return asdict(build_graph(compiled(source, format)))


@lru_cache(maxsize=64)
def equations(source: str, format: Format) -> list[dict[str, str]]:
    return symbolic.equations(compiled(source, format))


def row_for(model_id: str, source: str, format: Format, builtin: bool = False) -> dict[str, Any]:
    """Database row for a document. Raises :class:`ModelError` when it is invalid."""
    model = compiled(source, format).source
    sections = ("stocks", "flows", "auxiliaries", "constants", "lookups")
    return {
        "id": model_id,
        "name": model.name,
        "title": model.display_title,
        "description": model.description,
        "tags": model.tags,
        "counts": {section: len(getattr(model, section)) for section in sections},
        "builtin": builtin,
        "format": format,
        "source": source,
    }


def with_title(source: str, format: Format, title: str) -> str:
    """The same document under another title, keeping comments and layout when possible."""
    model = compiled(source, format).source
    wanted = model.model_copy(update={"title": title})
    quoted = json.dumps(title, ensure_ascii=False)
    pattern, text = {
        "yaml": (r"^title:.*$", f"title: {quoted}"),
        "toml": (r"^title\s*=.*$", f"title = {quoted}"),
        "json": (r'"title"\s*:\s*"(?:[^"\\]|\\.)*"', f'"title": {quoted}'),
    }[format]
    changed = re.sub(pattern, lambda _: text, source, count=1, flags=re.MULTILINE)
    return changed if _same(changed, format, wanted) else dumps(wanted, format)


def _same(source: str, format: Format, wanted: Model) -> bool:
    try:
        return loads(source, format) == wanted
    except ModelError:
        return False


def load_examples(store: Store, folder: Path | None) -> int:
    """Make the bundled examples in the store those of the folder; returns how many there are."""
    if folder is None or not folder.is_dir():
        return 0
    files = [p for p in sorted(folder.iterdir()) if p.suffix in SUFFIXES]
    ids = {path: f"example-{path.stem}" for path in files}
    for path, model_id in ids.items():
        source = path.read_text(encoding="utf-8")
        store.save_model(row_for(model_id, source, SUFFIXES[path.suffix], True))
    store.retire_examples(ids.values())
    return len(files)
