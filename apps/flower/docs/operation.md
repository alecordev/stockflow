# Operating Flower

- **It is optional.** Runs work the same without it. It keeps what it saw in memory and starts empty.
- **A task that "succeeded" is not a run that succeeded.** The task ends normally when a model fails,
  because the failure is recorded in the run. The interface and `GET /api/v1/runs` show the result of
  the run; Flower shows whether the workers work.
- **Cancel runs in the application, not here.** Revoking a task leaves its run waiting in the
  database, and the API sends it again once the queue is empty, or at its next start.
- **Access.** Compose publishes it on `127.0.0.1`. Set `FLOWER_BASIC_AUTH` before exposing it, and put
  it behind a proxy with TLS.
