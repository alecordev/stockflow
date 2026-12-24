# Stockflow jobs

What the API and the workers share about runs. It exists so that the worker needs no web framework
and neither application depends on the other.

| Module | Job |
|---|---|
| `settings` | `JobSettings`: the variables on which both sides must agree |
| `store` | SQLite and result folders; the only module with SQL |
| `execution` | Checks a request against its model; executes one run |
| `queue` | The Celery application and its configuration |

## Life of a run

`queued`, then `running`, then `succeeded`, `failed` or `cancelled`.

- **Claimed once.** `start_run` changes `queued` to `running` in one statement. A message that is
  delivered twice finds nothing to claim.
- **Finished once.** `finish_run` changes only active runs, so the first final status wins when a
  cancellation and a completion coincide.
- **Cancelled** at once while waiting. A running one is asked: the statement that saves progress (at
  most every 0.15 s) also tells the worker whether to stop.
- **Alive.** A thread writes a heartbeat every 10 s. `fail_abandoned` fails runs without one.
- **Limited.** A run stops itself after `STOCKFLOW_RUN_TIMEOUT_SECONDS`. Celery kills the process
  60 s later if that did not work; in the local mode the process records the failure and ends itself after 30 s.
- **No orphans.** `join_pool` makes every pool process watch its parent and end with it.

`Store.prepare` creates the tables and adds columns that older databases lack. It is safe to call from
several processes at once.

Tests: `uv run pytest packages/jobs`.
