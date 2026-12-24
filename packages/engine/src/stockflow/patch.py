"""Change a document's text only where its content changes, so comments and layout survive."""

from __future__ import annotations

import io
import json
import re
from collections.abc import Callable, MutableMapping
from typing import Any

from .errors import ModelError
from .loader import Format, build_model, dumps, loads, parse_document, to_dict
from .schema import Model

Tree = MutableMapping[str, Any]


def patch(source: str, format: Format, definition: dict[str, Any]) -> str:
    """The text of ``source`` with the content of ``definition``, as given by ``to_dict``.

    Raises :class:`ModelError` when either is not a valid document. If the text cannot be changed
    in place, the document is written anew, without its comments.
    """
    wanted = build_model(definition)
    old, new = to_dict(loads(source, format)), to_dict(wanted)
    if old == new:
        return source
    try:
        changed = {"yaml": _yaml, "toml": _toml, "json": _json}[format](source, old, new)
        if _reads_as(changed, format, wanted):
            return changed
    except Exception:  # an editing library met something unusual; the content matters more
        pass
    return dumps(wanted, format)


def _reads_as(text: str, format: Format, wanted: Model) -> bool:
    try:
        return loads(text, format) == wanted
    except ModelError:
        return False


def _apply(
    tree: Tree,
    old: dict[str, Any],
    new: dict[str, Any],
    create: Callable[[Any, int], Any],
    insert: Callable[[Tree, int, str, Any], None],
    depth: int = 0,
) -> None:
    for key in old.keys() - new.keys():
        tree.pop(key, None)
    for position, (key, value) in enumerate(new.items()):
        before = old.get(key)
        if key in old and before == value:
            continue
        inside = tree.get(key)
        if isinstance(value, dict) and isinstance(before, dict) and hasattr(inside, "keys"):
            _apply(inside, before, value, create, insert, depth + 1)  # type: ignore[arg-type]
        elif key in tree:
            tree[key] = create(value, depth + 1)
        else:
            insert(tree, position, key, create(value, depth + 1))


def _yaml(source: str, old: dict[str, Any], new: dict[str, Any]) -> str:
    from ruamel.yaml import YAML
    from ruamel.yaml.comments import CommentedMap, CommentedSeq

    editor = YAML()
    editor.preserve_quotes = True
    editor.width = 4096  # do not break lines that were not broken
    if re.search(r"^\S.*:[ \t]*(?:#.*)?\n(?:[ \t]*(?:#.*)?\n)*[ ]+- ", source, re.MULTILINE):
        editor.indent(mapping=2, sequence=4, offset=2)
    tree = editor.load(source)

    def create(value: Any, depth: int) -> Any:
        made: Any
        if isinstance(value, dict):
            made = CommentedMap({k: create(v, depth + 1) for k, v in value.items()})
        elif isinstance(value, list):
            made = CommentedSeq([create(v, depth + 1) for v in value])
        else:
            return int(value) if isinstance(value, float) and value.is_integer() else value
        # Sections are written as blocks and everything in them on one line.
        if depth > 1 or isinstance(value, list):
            made.fa.set_flow_style()
        return made

    def insert(tree: Tree, position: int, key: str, value: Any) -> None:
        tree.insert(min(position, len(tree)), key, value)  # type: ignore[attr-defined]

    _apply(tree, old, new, create, insert)
    out = io.StringIO()
    editor.dump(tree, out)
    return out.getvalue()


def _toml(source: str, old: dict[str, Any], new: dict[str, Any]) -> str:
    import tomlkit

    tree = tomlkit.parse(source)

    def create(value: Any, depth: int) -> Any:
        if not isinstance(value, dict):
            return value
        made: Any = tomlkit.table() if depth == 1 else tomlkit.inline_table()
        for key, item in value.items():
            made[key] = create(item, depth + 1)
        return made

    def insert(tree: Tree, position: int, key: str, value: Any) -> None:
        tree[key] = value

    _apply(tree, old, new, create, insert)
    return tomlkit.dumps(tree)


def _json(source: str, old: dict[str, Any], new: dict[str, Any]) -> str:
    tree = parse_document(source, "json")

    def insert(tree: Tree, position: int, key: str, value: Any) -> None:
        items = list(tree.items())
        items.insert(position, (key, value))
        tree.clear()
        tree.update(items)

    _apply(tree, old, new, lambda value, depth: value, insert)
    return json.dumps(tree, indent=2, ensure_ascii=False) + "\n"
