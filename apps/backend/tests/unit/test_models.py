from unittest.mock import create_autospec

import pytest

from stockflow.errors import ModelError
from stockflow.loader import loads
from stockflow_api import models
from stockflow_jobs import Store

SOURCES = {
    "yaml": "# note\nname: a\ntitle: Old\nconstants: {k: 1}\n",
    "toml": '# note\nname = "a"\ntitle = "Old"\n[constants]\nk = 1\n',
    "json": '{"name": "a", "title": "Old", "constants": {"k": 1}}',
}


@pytest.mark.parametrize("format", SOURCES)
def test_with_title_changes_only_the_title(format):
    changed = models.with_title(SOURCES[format], format, 'New "one"')
    assert loads(changed, format).title == 'New "one"'
    assert ("# note" in changed) == (format != "json")


def test_with_title_adds_a_missing_title():
    assert loads(models.with_title("name: a\nconstants: {k: 1}", "yaml", "New")).title == "New"


def test_row_for_summarises_and_rejects():
    row = models.row_for("id", SOURCES["yaml"], "yaml", builtin=True)
    assert (row["title"], row["builtin"], row["counts"]["constants"]) == ("Old", True, 1)
    with pytest.raises(ModelError):
        models.row_for("id", "name: [", "yaml")


def test_compiled_is_cached_by_content():
    assert models.compiled(SOURCES["yaml"], "yaml") is models.compiled(SOURCES["yaml"], "yaml")


def test_load_examples(tmp_path):
    store = create_autospec(Store, instance=True)
    (tmp_path / "a.yaml").write_text(SOURCES["yaml"], encoding="utf-8")
    (tmp_path / "README.md").write_text("no model", encoding="utf-8")
    assert models.load_examples(store, tmp_path) == 1
    assert store.save_model.call_args.args[0]["id"] == "example-a"
    assert list(store.retire_examples.call_args.args[0]) == ["example-a"]
    store.retire_examples.reset_mock()
    assert models.load_examples(store, None) == 0
    assert models.load_examples(store, tmp_path / "missing") == 0
    store.retire_examples.assert_not_called()  # a wrong setting must not remove anything


def test_the_model_of_a_run_has_its_times_and_is_compiled_once():
    run = {"source": SOURCES["yaml"], "format": "yaml", "request": {}}
    assert models.executed(run) is models.compiled(SOURCES["yaml"], "yaml")
    longer = {**run, "request": {"time": {"stop": 7}}}
    assert models.executed(longer).model.time.stop == 7
    assert models.executed(longer) is models.executed({**longer})
