"""SQLite storage for models and runs.

Each operation opens its own connection, so the store works from any thread and process, including
workers in other containers of the same machine. SQLite in WAL mode does not work over a network
file system. Run results live as Parquet files next to the database, one folder per run.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import time
from collections.abc import Collection, Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ACTIVE = ("queued", "running")
FINISHED = ("succeeded", "failed", "cancelled")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS models (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL,
    tags TEXT NOT NULL, counts TEXT NOT NULL, builtin INTEGER NOT NULL, format TEXT NOT NULL,
    source TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, model_id TEXT NOT NULL REFERENCES models(id) ON DELETE CASCADE,
    model_title TEXT NOT NULL, source TEXT NOT NULL, format TEXT NOT NULL,
    kind TEXT NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL, progress REAL NOT NULL,
    message TEXT NOT NULL, error TEXT, request TEXT NOT NULL, cancel INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, duration_ms INTEGER,
    heartbeat_at TEXT
);
CREATE TABLE IF NOT EXISTS versions (
    model_id TEXT NOT NULL REFERENCES models(id) ON DELETE CASCADE, number INTEGER NOT NULL,
    created_at TEXT NOT NULL, title TEXT NOT NULL, format TEXT NOT NULL, source TEXT NOT NULL,
    PRIMARY KEY (model_id, number)
);
CREATE TABLE IF NOT EXISTS stories (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL, blocks TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS story_runs (
    story_id TEXT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE RESTRICT,
    PRIMARY KEY (story_id, run_id)
);
CREATE INDEX IF NOT EXISTS stories_by_run ON story_runs(run_id);
CREATE INDEX IF NOT EXISTS runs_by_model ON runs(model_id, created_at DESC);
CREATE INDEX IF NOT EXISTS runs_by_date ON runs(created_at DESC);
CREATE INDEX IF NOT EXISTS runs_by_status ON runs(status);
"""
#: Older versions of a model are forgotten.
KEPT_VERSIONS = 200
_FIRST_VERSION = """INSERT INTO versions
    SELECT id, 1, updated_at, title, format, source FROM models
    WHERE builtin = 0 AND id NOT IN (SELECT model_id FROM versions)"""
_ACTIVE = "status IN ('queued', 'running')"
_BUSY_SECONDS = 15  # that an operation waits for others
_FINISH = f"""UPDATE runs SET status = :status, message = :message, error = :error,
        progress = CASE WHEN :status = 'succeeded' THEN 1 ELSE progress END,
        finished_at = :now,
        duration_ms = CASE WHEN started_at IS NULL THEN NULL ELSE
            CAST(round((julianday(:now) - julianday(started_at)) * 86400000) AS INTEGER) END
    WHERE {_ACTIVE}"""


class InUse(Exception):
    """A story still shows the run that should be deleted."""


class Missing(Exception):
    """Something that a new row refers to was deleted in the meantime."""


def now(seconds_ago: float = 0) -> str:
    moment = datetime.now(UTC) - timedelta(seconds=seconds_ago)
    return moment.isoformat(timespec="milliseconds")


class Store:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.database = folder / "stockflow.db"
        self.runs_folder = folder / "runs"

    def prepare(self) -> None:
        self.runs_folder.mkdir(parents=True, exist_ok=True)
        self._use_wal()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")  # the API and workers may start together
            for statement in _SCHEMA.split(";"):
                db.execute(statement)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(runs)")}
            if "heartbeat_at" not in columns:  # databases created before workers were separate
                db.execute("ALTER TABLE runs ADD COLUMN heartbeat_at TEXT")
            # Models saved before there was a history start with their present text.
            db.execute(_FIRST_VERSION)

    def _use_wal(self) -> None:
        """SQLite does not wait for others here, so two programs that start together collide."""
        end = time.monotonic() + _BUSY_SECONDS
        while True:
            db = sqlite3.connect(self.database, timeout=_BUSY_SECONDS)
            try:
                db.execute("PRAGMA journal_mode = WAL")
                return
            except sqlite3.OperationalError:
                if time.monotonic() > end:
                    raise
            finally:
                db.close()
            time.sleep(0.05)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """A connection holding one transaction: committed on success, rolled back on error."""
        db = sqlite3.connect(self.database, timeout=_BUSY_SECONDS)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA synchronous = NORMAL")
            with db:
                yield db
        finally:
            db.close()

    def run_folder(self, run_id: str) -> Path:
        return self.runs_folder / run_id

    # -- models ------------------------------------------------------------------------

    def save_model(self, row: dict[str, Any], *, existing: bool = False) -> bool:
        """Insert a model, or update it while keeping its creation date.

        Each change of the text of a user's model is kept as a version. With ``existing``, a model
        that was deleted in the meantime stays deleted, and the answer is ``False``.
        """
        stamp = now()
        with self.connect() as db:
            if existing:  # a write, so that nobody can delete the model until this is done
                same = db.execute("UPDATE models SET id = id WHERE id = ?", (row["id"],))
                if same.rowcount == 0:
                    return False
            done = db.execute(
                """INSERT INTO models (id, name, title, description, tags, counts, builtin,
                       format, source, created_at, updated_at)
                   VALUES (:id, :name, :title, :description, :tags, :counts, :builtin,
                       :format, :source, :now, :now)
                   ON CONFLICT(id) DO UPDATE SET name = excluded.name, title = excluded.title,
                       description = excluded.description, tags = excluded.tags,
                       counts = excluded.counts, format = excluded.format,
                       source = excluded.source, updated_at = excluded.updated_at
                   WHERE builtin = excluded.builtin
                       AND (source != excluded.source OR format != excluded.format)""",
                {
                    **row,
                    "tags": json.dumps(row["tags"]),
                    "counts": json.dumps(row["counts"]),
                    "now": stamp,
                },
            )
            if done.rowcount == 1 and not row["builtin"]:
                db.execute(
                    """INSERT INTO versions
                       SELECT :id, coalesce(max(number), 0) + 1, :now, :title, :format, :source
                       FROM versions WHERE model_id = :id""",
                    {**{k: row[k] for k in ("id", "title", "format", "source")}, "now": stamp},
                )
                db.execute(
                    """DELETE FROM versions WHERE model_id = :id AND number <=
                       (SELECT max(number) FROM versions WHERE model_id = :id) - :kept""",
                    {"id": row["id"], "kept": KEPT_VERSIONS},
                )
        return True

    def retire_examples(self, kept: Collection[str]) -> None:
        """Remove bundled examples that are gone. Those with runs become models of the user."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")  # no run may start between looking and deleting
            for row in db.execute("SELECT id FROM models WHERE builtin = 1").fetchall():
                if row["id"] in kept:
                    continue
                used = db.execute("SELECT 1 FROM runs WHERE model_id = ? LIMIT 1", (row["id"],))
                if used.fetchone() is None:
                    db.execute("DELETE FROM models WHERE id = ?", (row["id"],))
                    continue
                db.execute("UPDATE models SET builtin = 0 WHERE id = ?", (row["id"],))
                db.execute(_FIRST_VERSION + " AND id = ?", (row["id"],))

    def models(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM models ORDER BY builtin, title COLLATE NOCASE")
            return [_model(row) for row in rows]

    def model(self, model_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM models WHERE id = ?", (model_id,)).fetchone()
        return _model(row) if row else None

    def versions(self, model_id: str) -> list[dict[str, Any]]:
        """History of a model without the texts, newest first."""
        with self.connect() as db:
            rows = db.execute(
                """SELECT number, created_at, title, format FROM versions
                   WHERE model_id = ? ORDER BY number DESC""",
                (model_id,),
            )
            return [dict(row) for row in rows]

    def version(self, model_id: str, number: int) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM versions WHERE model_id = ? AND number = ?", (model_id, number)
            ).fetchone()
        return dict(row) if row else None

    def delete_model(self, model_id: str) -> None:
        """Delete a model with its runs. Raises :class:`InUse` and changes nothing if a story
        shows one of them."""
        try:
            with self.connect() as db:
                runs = db.execute("SELECT id FROM runs WHERE model_id = ?", (model_id,)).fetchall()
                db.execute("DELETE FROM models WHERE id = ?", (model_id,))
        except sqlite3.IntegrityError as error:
            raise InUse(model_id) from error
        for run in runs:
            shutil.rmtree(self.run_folder(run["id"]), ignore_errors=True)

    # -- runs --------------------------------------------------------------------------

    def add_run(self, row: dict[str, Any]) -> None:
        """Raises :class:`Missing` if the model was deleted."""
        with _references(row["model_id"]), self.connect() as db:
            db.execute(
                """INSERT INTO runs (id, model_id, model_title, source, format, kind, name, status,
                       progress, message, request, created_at)
                   VALUES (:id, :model_id, :model_title, :source, :format, :kind, :name, 'queued',
                       0, 'Waiting for a worker', :request, :created_at)""",
                {**row, "request": json.dumps(row["request"]), "created_at": now()},
            )

    def run(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return _run(row) if row else None

    def runs(self, model_id: str | None, limit: int) -> list[dict[str, Any]]:
        where = "WHERE model_id = :model" if model_id else ""
        with self.connect() as db:
            rows = db.execute(
                f"SELECT * FROM runs {where} ORDER BY created_at DESC LIMIT :limit",
                {"model": model_id, "limit": limit},
            )
            return [_run(row) for row in rows]

    def active_runs(self, *statuses: str) -> list[str]:
        """Ids of unfinished runs, oldest first; optionally only those with the given statuses."""
        wanted = statuses or ACTIVE
        marks = ", ".join("?" * len(wanted))
        with self.connect() as db:
            rows = db.execute(
                f"SELECT id FROM runs WHERE status IN ({marks}) ORDER BY created_at", wanted
            )
            return [row["id"] for row in rows]

    def waiting_runs(self, seconds: float) -> list[str]:
        """Ids of runs that nobody has claimed for this time, oldest first."""
        with self.connect() as db:
            rows = db.execute(
                """SELECT id FROM runs WHERE status = 'queued' AND created_at < ?
                   ORDER BY created_at""",
                (now(seconds),),
            )
            return [row["id"] for row in rows]

    def start_run(self, run_id: str) -> bool:
        """Claim a queued run; False if it was cancelled or deleted meanwhile."""
        with self.connect() as db:
            done = db.execute(
                """UPDATE runs SET status = 'running', message = 'Running',
                       started_at = :now, heartbeat_at = :now
                   WHERE id = :id AND status = 'queued'""",
                {"now": now(), "id": run_id},
            )
            return done.rowcount == 1

    def beat(self, run_id: str) -> None:
        """Tell others that the worker of this run is alive."""
        with self.connect() as db:
            db.execute(
                f"UPDATE runs SET heartbeat_at = ? WHERE id = ? AND {_ACTIVE}", (now(), run_id)
            )

    def fail_abandoned(self, silent_seconds: float) -> list[str]:
        """Fail running runs whose worker has been silent for too long; returns their ids."""
        with self.connect() as db:  # one statement, so that no heartbeat comes in between
            rows = db.execute(
                f"{_FINISH} AND status = 'running' AND heartbeat_at < :limit RETURNING id",
                {
                    "status": "failed", "message": "Failed", "now": now(),
                    "error": "the worker stopped responding", "limit": now(silent_seconds),
                },
            ).fetchall()  # fmt: skip
        return [row["id"] for row in rows]

    def report(self, run_id: str, progress: float, message: str) -> bool:
        """Store progress; False if the run should stop."""
        with self.connect() as db:
            done = db.execute(
                f"""UPDATE runs SET progress = ?, message = ?
                    WHERE id = ? AND cancel = 0 AND {_ACTIVE}""",
                (progress, message, run_id),
            )
            return done.rowcount == 1

    def finish_run(self, run_id: str, status: str, message: str, error: str | None = None) -> bool:
        """Set the final status once; later calls change nothing and return False."""
        assert status in FINISHED
        with self.connect() as db:
            done = db.execute(
                f"{_FINISH} AND id = :id",
                {"id": run_id, "status": status, "message": message, "error": error, "now": now()},
            )
            return done.rowcount == 1

    def request_cancel(self, run_id: str) -> None:
        """Cancel a waiting run at once; ask the worker of a running one to stop."""
        with self.connect() as db:
            db.execute(
                """UPDATE runs SET status = 'cancelled', message = 'Cancelled', cancel = 1,
                       finished_at = ?
                   WHERE id = ? AND status = 'queued'""",
                (now(), run_id),
            )
            db.execute(
                f"""UPDATE runs SET cancel = 1, message = 'Cancelling'
                    WHERE id = ? AND {_ACTIVE}""",
                (run_id,),
            )

    def delete_run(self, run_id: str) -> None:
        """Delete a run and its files. Raises :class:`InUse` if a story shows it."""
        try:
            with self.connect() as db:
                db.execute("DELETE FROM runs WHERE id = ?", (run_id,))
        except sqlite3.IntegrityError as error:
            raise InUse(run_id) from error
        shutil.rmtree(self.run_folder(run_id), ignore_errors=True)

    # -- stories -----------------------------------------------------------------------

    def save_story(
        self, row: dict[str, Any], run_ids: Iterable[str], *, existing: bool = False
    ) -> bool:
        """Insert or replace a story. ``run_ids`` are the runs it shows; they cannot be deleted.

        Raises :class:`Missing` if one of them was. With ``existing``, a story that was deleted in
        the meantime stays deleted, and the answer is ``False``.
        """
        with _references(row["id"]), self.connect() as db:
            if existing:  # a write, so that nobody can delete the story until this is done
                same = db.execute("UPDATE stories SET id = id WHERE id = ?", (row["id"],))
                if same.rowcount == 0:
                    return False
            db.execute(
                """INSERT INTO stories (id, title, description, blocks, created_at, updated_at)
                   VALUES (:id, :title, :description, :blocks, :now, :now)
                   ON CONFLICT(id) DO UPDATE SET title = excluded.title,
                       description = excluded.description, blocks = excluded.blocks,
                       updated_at = excluded.updated_at""",
                {**row, "blocks": json.dumps(row["blocks"]), "now": now()},
            )
            db.execute("DELETE FROM story_runs WHERE story_id = ?", (row["id"],))
            db.executemany(
                "INSERT INTO story_runs VALUES (?, ?)", [(row["id"], r) for r in set(run_ids)]
            )
        return True

    def stories(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM stories ORDER BY updated_at DESC")
            return [_story(row) for row in rows]

    def story(self, story_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM stories WHERE id = ?", (story_id,)).fetchone()
        return _story(row) if row else None

    def delete_story(self, story_id: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM stories WHERE id = ?", (story_id,))


@contextmanager
def _references(row_id: str) -> Iterator[None]:
    try:
        yield
    except sqlite3.IntegrityError as error:
        raise Missing(row_id) from error


def _model(row: sqlite3.Row) -> dict[str, Any]:
    return {
        **dict(row),
        "tags": json.loads(row["tags"]),
        "counts": json.loads(row["counts"]),
        "builtin": bool(row["builtin"]),
    }


def _story(row: sqlite3.Row) -> dict[str, Any]:
    return {**dict(row), "blocks": json.loads(row["blocks"])}


def _run(row: sqlite3.Row) -> dict[str, Any]:
    return {**dict(row), "request": json.loads(row["request"])}
