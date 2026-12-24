"""The Celery application, configured the same way for the API and the workers.

A message carries only the id of a run; the store has everything else and is the only truth.
Claiming a run is atomic there, so a message that is delivered twice does no harm.
"""

from __future__ import annotations

from celery import Celery

RUN_TASK = "stockflow.run"
QUEUE = "stockflow"
#: After the time limit of the run itself, which is reported properly, Celery kills the process.
HARD_LIMIT_MARGIN = 60
#: Then a new process takes over, which returns the memory of large runs to the system.
RUNS_PER_PROCESS = 50


def make_celery(
    redis_url: str, run_timeout_seconds: float, *, answer_seconds: float | None = None
) -> Celery:
    """``answer_seconds`` limits how long Redis may take to answer. Only for those who publish:
    a worker waits for messages, which looks the same.
    """
    options: dict[str, float] = {"socket_connect_timeout": 3, "socket_keepalive": True}
    if answer_seconds is not None:
        options["socket_timeout"] = answer_seconds
    app = Celery("stockflow", broker=redis_url)
    app.conf.update(
        task_default_queue=QUEUE,
        task_ignore_result=True,
        task_serializer="json",
        accept_content=["json"],
        task_time_limit=run_timeout_seconds + HARD_LIMIT_MARGIN,
        # Late acknowledgement with a prefetch of one: a worker holds no messages beyond the runs
        # it is executing, so a long run never blocks one that another worker could take.
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        worker_max_tasks_per_child=RUNS_PER_PROCESS,
        # A run survives a lost connection to Redis: its state is in the store.
        worker_cancel_long_running_tasks_on_connection_loss=False,
        # Events for Flower.
        worker_send_task_events=True,
        task_send_sent_event=True,
        broker_connection_retry_on_startup=True,
        # The API must answer quickly when Redis is down instead of retrying.
        task_publish_retry=False,
        broker_transport_options=options,
    )
    return app
