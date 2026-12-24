import copy

import pytest

from stockflow.errors import ModelError
from stockflow.loader import dumps, load, loads, to_dict
from stockflow.patch import patch

YAML = """\
# About this model.
name: tank   # a slug
time: {stop: 20, step: 0.5}

constants:
  rate: 5            # litres per minute
  leak: {value: 0.1, range: [0, 1]}
stocks:
  # The only stock.
  water: {initial: 0, inflows: [filling], outflows: [draining]}
flows:
  filling: rate
  draining: "leak * water"   # Torricelli would disagree
charts:
  - {title: Water, y: [water]}
"""


def changed(source, format, edit):
    definition = copy.deepcopy(to_dict(loads(source, format)))
    edit(definition)
    text = patch(source, format, definition)
    assert to_dict(loads(text, format)) == definition
    return text


def test_only_the_changed_lines_change():
    def edit(d):
        d["constants"]["rate"] = 7
        d["flows"]["draining"] = {"equation": "leak * water ** 0.5", "unit": "litre"}
        d["auxiliaries"] = {"level": {"equation": "water / 2", "unit": "m"}}
        d["layout"] = {"water": [100, 50]}

    text = changed(YAML, "yaml", edit)
    assert "rate: 7            # litres per minute" in text
    for kept in ("# About this model.", "# a slug", "# The only stock.", "- {title: Water, y"):
        assert kept in text
    assert "level: {equation: water / 2, unit: m}" in text
    assert "water: [100, 50]" in text
    same = set(YAML.splitlines()) & set(text.splitlines())
    assert len(same) >= len(YAML.splitlines()) - 3


def test_unchanged_documents_are_returned_as_they_are():
    assert patch(YAML, "yaml", to_dict(loads(YAML))) == YAML


def test_rename_and_delete():
    def edit(d):
        d["constants"] = {"speed": d["constants"]["rate"], "leak": d["constants"]["leak"]}
        d["flows"]["filling"] = "speed"
        del d["charts"]

    text = changed(YAML, "yaml", edit)
    assert text.index("speed: 5") < text.index("leak:")
    assert "Torricelli" in text


@pytest.mark.parametrize("format", ["toml", "json"])
def test_other_formats(format):
    source = dumps(loads(YAML), format)
    if format == "toml":
        source = "# Keep me.\n" + source

    def edit(d):
        d["constants"]["rate"] = 7
        d["constants"]["area"] = {"value": 3, "unit": "m2"}
        d["layout"] = {"water": [1, 2]}

    text = changed(source, format, edit)
    assert format == "json" or text.startswith("# Keep me.")


def test_every_example_can_be_edited(examples):
    for path in sorted(examples.glob("*.*")):
        if path.suffix == ".md":
            continue
        format = {".yaml": "yaml", ".toml": "toml", ".json": "json"}[path.suffix]
        source = path.read_text(encoding="utf-8")
        name = next(iter(load(path).stocks))

        def edit(d, name=name):
            d.setdefault("layout", {})[name] = [12.5, 7]
            d["title"] = "Changed: yes"

        text = changed(source, format, edit)
        if format == "yaml":
            comments = [line for line in source.splitlines() if line.strip().startswith("#")]
            assert all(line in text for line in comments), path.name
            lost = set(source.splitlines()) - set(text.splitlines())
            assert len(lost) <= 3, (path.name, lost)


def test_invalid_definitions_are_refused():
    with pytest.raises(ModelError):
        patch(YAML, "yaml", {"name": "Not a slug"})
