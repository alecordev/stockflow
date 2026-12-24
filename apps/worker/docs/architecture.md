# Worker design

```
API --(run id)--> Redis --> worker: main process --> child processes --> SQLite + Parquet
                    ^                 |
                    +---- events, ping+---> Flower
```

`main.py` is all there is: it creates the Celery application, registers one task and starts it. The
work itself is `stockflow_jobs.execution`, which the local mode of the API uses too.

## When something fails

| Event | What happens |
|---|---|
| The model fails, for example a division by zero | The run fails with the message for the modeller |
| A child process dies, for example out of memory | Celery replaces it. The run fails after 60 s without heartbeat |
| The container is killed | The same. Runs that were waiting are taken by other workers |
| `docker stop` | No new runs; the current ones get 60 s to finish (`stop_grace_period`) |
| Only the main process is killed | Its child processes notice and end themselves |
| Redis stops | Current runs finish, because their state is in SQLite. The worker reconnects |
| Redis loses its data | The API sends waiting runs again within a minute, and when it starts |
| A message arrives twice | The second finds the run claimed and does nothing |

Failed runs are not repeated automatically; see D3 in [decisions](../../../docs/decisions.md).

## Scaling

Total simultaneous runs = containers x `STOCKFLOW_WORKERS`. More than one per core gains nothing.
Use more runs per container to save memory (the main process is shared), and more containers to
isolate failures. All of them must be on the machine that holds the data volume (D1).
