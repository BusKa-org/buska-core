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

from apscheduler.job import Job
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.base import STATE_RUNNING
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
    register_jobs: Callable[[Callable[..., Job]], None],
) -> None:
    """Bind the scheduler to app and start it.

    register_jobs runs only when RUN_SCHEDULER is on and gets ``add_job``
    with ``replace_existing=True``: the store persists jobs across restarts,
    so re-adding the same ids must not raise ConflictingIdError.
    """
    # The scheduler is module-level (with_app_context needs that), so a second
    # create_app() in the same process (tests) must rebind it, not crash.
    if scheduler.running:
        scheduler.shutdown(wait=False)

    app.config.setdefault(
        "SCHEDULER_JOBSTORES", {"default": SQLAlchemyJobStore(url=settings.SCHEDULER_JOBSTORE_URL)}
    )
    # Jobs added by API workers are only seen at the runner's next wakeup,
    # often well past APScheduler's 1s default grace: run them late, not never.
    app.config.setdefault("SCHEDULER_JOB_DEFAULTS", {"misfire_grace_time": None})
    scheduler.init_app(app)

    if settings.RUN_SCHEDULER:
        register_jobs(functools.partial(scheduler.add_job, replace_existing=True))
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
    # running in production without anyone noticing. The persistent store can
    # hold jobs even with RUN_SCHEDULER off, and FLASK_DEBUG makes
    # flask-apscheduler skip start(), so check the state too.
    if scheduler.state != STATE_RUNNING:
        raise SystemExit("Scheduler is not running. Is RUN_SCHEDULER on (and FLASK_DEBUG off)?")
    if not jobs:
        raise SystemExit("No jobs registered. Is RUN_SCHEDULER on?")

    logger.info("Scheduler up with %d jobs: %s", len(jobs), [job.id for job in jobs])
    threading.Event().wait()  # APScheduler runs in its own thread; just block here.
