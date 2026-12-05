import pytest
from apscheduler.schedulers.base import STATE_PAUSED, STATE_RUNNING
from flask import Flask, current_app
from flask_apscheduler import APScheduler

from buska_core import scheduler as sched_mod
from buska_core.config import Settings
from buska_core.scheduler import init_scheduler, run_scheduler_forever, with_app_context

job_scheduler = APScheduler()


@with_app_context(job_scheduler)
def app_name_job():
    return current_app.name


def _register_tick(add_job):
    add_job(id="tick", func=app_name_job, trigger="interval", hours=1)


@pytest.fixture()
def make_app(monkeypatch, tmp_path):
    started = []

    def make(run, register=_register_tick, scheduler=None):
        monkeypatch.delenv("FLASK_ENV", raising=False)
        monkeypatch.setenv("RUN_SCHEDULER", "true" if run else "")
        monkeypatch.setenv("SCHEDULER_JOBSTORE_URL", f"sqlite:///{tmp_path}/jobs.sqlite")
        scheduler = scheduler or APScheduler()
        app = Flask("testapp")
        init_scheduler(app, scheduler, settings=Settings.load(), register_jobs=register)
        started.append(scheduler)
        return app, scheduler

    yield make
    for s in started:
        if s.running:
            s.shutdown(wait=False)


def test_gate_on_registers_jobs_and_runs(make_app):
    app, scheduler = make_app(run=True)
    assert [j.id for j in scheduler.get_jobs()] == ["tick"]
    assert scheduler.state == STATE_RUNNING
    assert app.config["SCHEDULER_JOBSTORES"]["default"].engine.url.drivername == "sqlite"


def test_gate_off_starts_paused_and_add_job_reaches_store(make_app):
    registered = []
    _, scheduler = make_app(run=False, register=registered.append)
    assert registered == []
    assert scheduler.state == STATE_PAUSED
    scheduler.add_job(id="adhoc", func=app_name_job, trigger="date", run_date="2099-01-01")
    assert scheduler.get_job("adhoc") is not None


def test_with_app_context_uses_scheduler_app(make_app):
    make_app(run=False, register=lambda s: None, scheduler=job_scheduler)
    assert app_name_job() == "testapp"


def test_with_app_context_without_app_skips():
    lonely = APScheduler()
    lonely.app = None

    @with_app_context(lonely)
    def job():
        raise AssertionError("must not run")

    assert job() is None


def test_run_forever_fails_loudly_without_jobs(make_app):
    app, _ = make_app(run=False, register=lambda s: None)
    with pytest.raises(SystemExit, match="not running"):
        run_scheduler_forever(lambda: app)


def test_run_forever_fails_loudly_when_running_without_jobs(make_app):
    app, _ = make_app(run=True, register=lambda s: None)
    with pytest.raises(SystemExit, match="No jobs registered"):
        run_scheduler_forever(lambda: app)


def test_restart_with_persisted_jobs_replaces_them(make_app):
    make_app(run=True)[1].shutdown(wait=False)
    _, scheduler = make_app(run=True)
    assert [j.id for j in scheduler.get_jobs()] == ["tick"]


def test_init_twice_on_same_scheduler_rebinds(make_app):
    shared = APScheduler()
    make_app(run=False, register=lambda s: None, scheduler=shared)
    app, _ = make_app(run=False, register=lambda s: None, scheduler=shared)
    assert shared.app is app


def test_run_forever_blocks_when_jobs_exist(make_app, monkeypatch):
    app, _ = make_app(run=True)
    waited = []

    class FakeEvent:
        def wait(self):
            waited.append(True)

    monkeypatch.setattr(sched_mod.threading, "Event", FakeEvent)
    run_scheduler_forever(lambda: app)
    assert waited == [True]
