"""The store against a real temporary SQLite file: its SQL is what there is to test."""

import sqlite3
import subprocess
import sys

import pytest

from stockflow_jobs import Store
from stockflow_jobs.store import InUse, Missing, now

MODEL = {
    "id": "m", "name": "tank", "title": "Tank", "description": "", "tags": ["a"],
    "counts": {"stocks": 1}, "builtin": False, "format": "yaml", "source": "name: tank",
}  # fmt: skip
RUN = {
    "model_id": "m", "model_title": "Tank", "source": "name: tank", "format": "yaml",
    "kind": "simulate", "name": "Simulation", "request": {"kind": "simulate"},
}  # fmt: skip


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    store.prepare()
    store.save_model(MODEL)
    return store


def add(store, run_id):
    store.add_run({**RUN, "id": run_id})
    return run_id


def test_models_are_saved_updated_and_deleted_with_their_runs(store):
    created = store.model("m")
    assert created["tags"] == ["a"]
    assert created["builtin"] is False
    store.save_model({**MODEL, "title": "Bigger", "source": "name: tank # 2"})
    assert store.model("m")["title"] == "Bigger"
    assert store.model("m")["created_at"] == created["created_at"]
    assert [m["id"] for m in store.models()] == ["m"]
    store.run_folder(add(store, "r")).mkdir()
    store.delete_model("m")
    assert store.model("m") is None
    assert store.run("r") is None
    assert not store.run_folder("r").exists()


def test_a_run_is_claimed_once(store):
    add(store, "r")
    assert store.run("r")["status"] == "queued"
    assert store.start_run("r")
    assert not store.start_run("r"), "a second delivery of the message must do nothing"
    assert store.report("r", 0.5, "Running")
    assert store.run("r")["progress"] == 0.5
    assert store.finish_run("r", "succeeded", "Finished")
    assert not store.finish_run("r", "failed", "Failed"), "the first final status wins"
    run = store.run("r")
    assert (run["status"], run["progress"]) == ("succeeded", 1)
    assert run["duration_ms"] >= 0


def test_lists_are_filtered_and_ordered(store):
    for run_id in ("a", "b", "c"):
        add(store, run_id)
    store.start_run("b")
    assert store.active_runs() == ["a", "b", "c"]
    assert store.active_runs("queued") == ["a", "c"]
    assert len(store.runs("m", 2)) == 2
    assert store.runs("other", 9) == []


def test_waiting_runs_cancel_at_once_and_running_ones_are_asked(store):
    store.request_cancel(add(store, "waiting"))
    assert store.run("waiting")["status"] == "cancelled"
    assert not store.start_run("waiting")
    store.start_run(add(store, "running"))
    store.request_cancel("running")
    assert store.run("running")["status"] == "running"
    assert not store.report("running", 0.5, "Running"), "the worker learns that it should stop"
    store.finish_run("waiting", "succeeded", "")
    assert store.run("waiting")["status"] == "cancelled"


def test_only_runs_with_a_silent_worker_are_abandoned(store):
    for run_id in ("silent", "alive", "waiting"):
        add(store, run_id)
    store.start_run("silent")
    store.start_run("alive")
    with store.connect() as db:
        db.execute("UPDATE runs SET heartbeat_at = ?", (now(seconds_ago=120),))
    store.beat("alive")
    assert store.fail_abandoned(60) == ["silent"]
    assert store.run("silent")["error"] == "the worker stopped responding"
    assert store.active_runs() == ["alive", "waiting"]


def test_delete_run_removes_its_files(store):
    folder = store.run_folder(add(store, "r"))
    folder.mkdir()
    store.delete_run("r")
    assert store.run("r") is None
    assert not folder.exists()


def test_older_databases_are_upgraded(store):
    with store.connect() as db:
        db.execute("ALTER TABLE runs DROP COLUMN heartbeat_at")
    add(store, "old")
    store.prepare()
    store.prepare()
    assert store.run("old")["heartbeat_at"] is None


def test_a_failed_transaction_changes_nothing(store):
    def fail_halfway():
        with store.connect() as db:
            db.execute("DELETE FROM models")
            db.execute("INSERT INTO runs (id) VALUES ('x')")

    with pytest.raises(sqlite3.IntegrityError):
        fail_halfway()
    assert store.model("m")


def test_every_changed_text_becomes_a_version(store):
    row = {
        "id": "v", "name": "v", "title": "One", "description": "", "tags": [], "counts": {},
        "builtin": False, "format": "yaml", "source": "a",
    }  # fmt: skip
    store.save_model(row)
    store.save_model(row)
    store.save_model({**row, "title": "Two", "source": "b"})
    assert [(v["number"], v["title"]) for v in store.versions("v")] == [(2, "Two"), (1, "One")]
    assert store.version("v", 1)["source"] == "a"
    assert store.version("v", 3) is None
    store.save_model({**row, "id": "example", "builtin": True})
    assert store.versions("example") == []
    store.delete_model("v")
    assert store.versions("v") == []


def test_old_versions_are_forgotten(store, monkeypatch):
    monkeypatch.setattr("stockflow_jobs.store.KEPT_VERSIONS", 3)
    row = {**store.model("m"), "builtin": False}
    for number in range(6):
        store.save_model({**row, "source": f"text {number}"})
    numbers = [v["number"] for v in store.versions("m")]
    assert len(numbers) == 3
    assert numbers == sorted(numbers, reverse=True)


def test_models_without_history_get_one(store):
    with store.connect() as db:
        db.execute("DELETE FROM versions")
        db.execute("UPDATE models SET builtin = 0")
    store.prepare()
    store.prepare()
    assert [v["number"] for v in store.versions("m")] == [1]


def story(blocks=(), **change):
    return {"id": "s", "title": "Water", "description": "", "blocks": list(blocks), **change}


def test_stories_are_saved_replaced_and_deleted(store):
    add(store, "r")
    store.save_story(story([{"kind": "diagram", "run_id": "r"}]), ["r", "r"])
    first = store.story("s")
    assert first["blocks"] == [{"kind": "diagram", "run_id": "r"}]
    store.save_story(story(title="More water"), [])
    assert [(s["title"], s["blocks"]) for s in store.stories()] == [("More water", [])]
    assert store.story("s")["created_at"] == first["created_at"]
    store.delete_story("s")
    assert store.story("s") is None


def test_runs_of_a_story_are_kept(store):
    folder = store.run_folder(add(store, "r"))
    folder.mkdir()
    store.save_story(story(), ["r"])
    for delete, name in ((store.delete_run, "r"), (store.delete_model, "m")):
        with pytest.raises(InUse):
            delete(name)
        assert store.run("r")
        assert store.model("m")
        assert folder.exists()
    store.save_story(story(), [])
    store.delete_model("m")
    assert not folder.exists()


def test_a_story_cannot_show_a_missing_run(store):
    with pytest.raises(Missing):
        store.save_story(story(), ["nothing"])
    assert store.stories() == []


def test_an_update_does_not_bring_back_a_deleted_model(store):
    assert store.save_model(MODEL)
    assert store.save_model({**MODEL, "source": "name: tank # 3"}, existing=True)
    store.delete_model(MODEL["id"])
    assert not store.save_model({**MODEL, "source": "name: tank # 4"}, existing=True)
    assert store.model(MODEL["id"]) is None


def test_an_update_does_not_bring_back_a_deleted_story(store):
    assert store.save_story(story(), [])
    assert store.save_story(story(title="New"), [], existing=True)
    store.delete_story("s")
    assert not store.save_story(story(), [], existing=True)
    assert store.stories() == []


def test_a_run_of_a_deleted_model_is_not_stored(store):
    store.delete_model("m")
    with pytest.raises(Missing):
        add(store, "r")
    assert store.active_runs() == []


def test_only_runs_that_wait_for_long_count_as_waiting(store):
    for run_id in ("old", "new", "claimed"):
        add(store, run_id)
    store.start_run("claimed")
    with store.connect() as db:
        db.execute("UPDATE runs SET created_at = ? WHERE id != 'new'", (now(seconds_ago=60),))
    assert store.waiting_runs(30) == ["old"]


PREPARE = """
import sys
from pathlib import Path
from stockflow_jobs import Store

print("ready", flush=True)
for folder in sys.stdin:
    Store(Path(folder.strip())).prepare()
    print("done", flush=True)
"""


def test_programs_that_start_together_prepare_the_same_folder(tmp_path):
    programs = [
        subprocess.Popen(
            [sys.executable, "-c", PREPARE], text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        for _ in range(3)
    ]  # fmt: skip
    try:
        assert [program.stdout.readline() for program in programs] == ["ready\n"] * 3
        for number in range(40):
            for program in programs:
                program.stdin.write(f"{tmp_path / str(number)}\n")
                program.stdin.flush()
            answers = [program.stdout.readline() for program in programs]
            assert answers == ["done\n"] * 3, [p.stderr.read() for p in programs if p.poll()]
    finally:
        for program in programs:
            program.communicate(timeout=20)


def test_examples_that_are_gone_are_removed_or_given_to_the_user(store):
    for name in ("kept", "gone", "used"):
        store.save_model({**MODEL, "id": name, "builtin": True})
    store.add_run({**RUN, "id": "r", "model_id": "used"})
    store.retire_examples(["kept"])
    assert store.model("gone") is None
    assert store.model("kept")["builtin"]
    assert store.versions("kept") == []
    assert not store.model("used")["builtin"], "its runs are the user's"
    assert store.run("r")
    assert [v["number"] for v in store.versions("used")] == [1]
    assert store.model("m"), "models of the user stay"
    # Should the example return, it does not overwrite what the user made of the old one.
    store.save_model({**MODEL, "id": "used", "source": "name: tank # new", "builtin": True})
    assert store.model("used")["source"] == MODEL["source"]
