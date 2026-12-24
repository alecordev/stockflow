"""Read and write model documents in YAML, TOML and JSON."""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

import tomli_w
import yaml
from pydantic import ValidationError

from .errors import Issue, ModelError
from .schema import Model

Format = Literal["yaml", "toml", "json"]
SUFFIXES: dict[str, Format] = {".yaml": "yaml", ".yml": "yaml", ".toml": "toml", ".json": "json"}


class _Loader(yaml.CSafeLoader):
    """Safe loader that rejects duplicate keys."""


def _mapping(loader: _Loader, node: yaml.MappingNode) -> dict[Any, Any]:
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if key in result:
            line = key_node.start_mark.line + 1
            raise yaml.YAMLError(f"duplicate key '{key}' on line {line}")
        result[key] = loader.construct_object(value_node, deep=True)
    return result


_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key in object")
    return result


def parse_document(source: str, format: Format = "yaml") -> dict[str, Any]:
    """Parse text into plain data without validating the model."""
    try:
        if format == "yaml":
            # Aliases can make a tiny document expand to gigabytes.
            if any(isinstance(e, yaml.AliasEvent) for e in yaml.parse(source, yaml.CSafeLoader)):
                raise yaml.YAMLError("YAML aliases are not supported")
            data = yaml.load(source, Loader=_Loader)
        elif format == "toml":
            data = tomllib.loads(source)
        else:
            data = json.loads(source, object_pairs_hook=_unique)
    except (yaml.YAMLError, ValueError, RecursionError, TypeError) as error:
        raise ModelError([Issue("", f"cannot read {format.upper()}: {error}")]) from error
    if not isinstance(data, dict):
        raise ModelError([Issue("", "the document must be a mapping of sections")])
    return data


_INTERNAL = re.compile(r"\[key\]|[\w-]+\[.*\]|str|int|float|[A-Z]\w*Spec")


def issue_path(location: Iterable[str | int]) -> str:
    """Location of a Pydantic error as the modeller knows it, without names of validators."""
    parts = [str(part) for part in location]
    keep = [p for i, p in enumerate(parts) if i == 0 or not _INTERNAL.fullmatch(p)]
    return ".".join(keep)


def build_model(data: dict[str, Any]) -> Model:
    """Validate plain data against the schema."""
    try:
        return Model.model_validate(data)
    except ValidationError as error:
        issues = []
        for item in error.errors():
            issues.append(Issue(issue_path(item["loc"]), item["msg"].removeprefix("Value error, ")))
        raise ModelError(issues) from error


def loads(source: str, format: Format = "yaml") -> Model:
    return build_model(parse_document(source, format))


def load(path: str | Path) -> Model:
    """Load a model file; the format follows the file extension."""
    path = Path(path)
    format = SUFFIXES.get(path.suffix.lower())
    if format is None:
        raise ModelError([Issue("", f"unknown file type '{path.suffix}': use .yaml, .toml, .json")])
    return loads(path.read_text(encoding="utf-8"), format)


def to_dict(model: Model) -> dict[str, Any]:
    """Compact plain data: defaults are dropped and shorthand is used where it applies."""
    data = model.model_dump(exclude_defaults=True, mode="json", by_alias=True)
    data = {"version": 1, "name": model.name, **data}
    for section, key in (
        ("constants", "value"),
        ("flows", "equation"),
        ("auxiliaries", "equation"),
        ("lookups", "points"),
        ("tests", "check"),
    ):
        for name, item in data.get(section, {}).items():
            if list(item) == [key]:
                data[section][name] = item[key]
            elif key in item:  # what a reader looks for comes first
                data[section][name] = {key: item.pop(key), **item}
    return data


class _Dumper(yaml.SafeDumper):
    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        super().increase_indent(flow, False)


def _represent_list(dumper: _Dumper, value: list[Any]) -> yaml.Node:
    flat = all(not isinstance(v, dict) for v in value)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", value, flow_style=flat)


def _represent_float(dumper: _Dumper, value: float) -> yaml.Node:
    if value.is_integer() and abs(value) < 1e15:
        return dumper.represent_int(int(value))
    text = repr(value)
    # YAML 1.1 only reads exponents as numbers when the mantissa has a dot.
    if "e" in text and "." not in text:
        text = text.replace("e", ".0e")
    return dumper.represent_scalar("tag:yaml.org,2002:float", text)


_Dumper.add_representer(list, _represent_list)
_Dumper.add_representer(float, _represent_float)


def dumps(model: Model, format: Format = "yaml") -> str:
    data = to_dict(model)
    if format == "json":
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if format == "toml":
        return tomli_w.dumps(data)
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)
