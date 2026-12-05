"""APScheduler wiring shared by API workers and the dedicated scheduler process.

Needs the ``scheduler`` extra. Every process starts the scheduler against
one SQLAlchemyJobStore (Postgres in production): API workers start it
paused, so ``add_job()`` from a request reaches the shared store instead of
a local pending list nobody reads; only the process with RUN_SCHEDULER on
registers the periodic jobs and actually runs due jobs, so N gunicorn
workers don't run each job N times.

Jobs are pickled into the store, and a Flask app doesn't pickle, so jobs get
no ``args=[app]``: they read ``scheduler.app`` instead (see with_app_context).
"""

import atexit
import functools
import logging
import threading
from collections.abc import Callable
from typing import Any, TypeVar

from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from flask import Flask
from flask_apscheduler import APScheduler

from buska_core.config import Settings

logger = logging.getLogger(__name__)

R = TypeVar("R")


def init_scheduler(
    app: Flask,
    scheduler: APScheduler,
    *,
    settings: Settings,
    register_jobs: Callable[[APScheduler], None],
) -> None:
    """Bind the scheduler to app and start it; register_jobs runs only when RUN_SCHEDULER is on."""
    app.config.setdefault(
        "SCHEDULER_JOBSTORES", {"default": SQLAlchemyJobStore(url=settings.SCHEDULER_JOBSTORE_URL)}
    )
    scheduler.init_app(app)

    if settings.RUN_SCHEDULER:
        register_jobs(scheduler)
    else:
        logger.info("RUN_SCHEDULER off: no periodic jobs registered in this process.")

    scheduler.start(paused=not settings.RUN_SCHEDULER)
    atexit.register(lambda: scheduler.running and scheduler.shutdown())


def with_app_context(
    scheduler: APScheduler,
) -> Callable[[Callable[..., R]], Callable[..., R | None]]:
    """Decorator running a job inside ``scheduler.app``'s app context.

    Apply it at module level (``@with_app_context(scheduler)``): the job store
    pickles jobs by module:name reference, which must resolve to the wrapper.
    """

    def decorator(job: Callable[..., R]) -> Callable[..., R | None]:
        @functools.wraps(job)
        def wrapper(*args: Any, **kwargs: Any) -> R | None:
            app = scheduler.app
            if app is None:
                logger.error("Job %s skipped: scheduler has no Flask app.", job.__name__)
                return None
            with app.app_context():
                return job(*args, **kwargs)

        return wrapper

    return decorator


def run_scheduler_forever(create_app: Callable[[], Flask]) -> None:
    """Entry point for the dedicated scheduler process (no HTTP)."""
    app = create_app()
    scheduler: APScheduler = app.apscheduler  # type: ignore[attr-defined]
    jobs = scheduler.get_jobs()

    # Fail loudly: a misconfigured scheduler idling silently is how jobs stop
    # running in production without anyone noticing.
    if not jobs:
        raise SystemExit("No jobs registered. Is RUN_SCHEDULER on?")

    logger.info("Scheduler up with %d jobs: %s", len(jobs), [job.id for job in jobs])
    threading.Event().wait()  # APScheduler runs in its own thread; just block here.
