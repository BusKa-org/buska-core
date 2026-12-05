from types import SimpleNamespace

import pytest
from flask import Flask, request
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from buska_core.testing import Actor, AuthenticatedClient, QueryCounter, require_test_database

pytest_plugins = ["pytester"]


def test_authenticated_client_merges_default_headers():
    app = Flask(__name__)

    @app.route("/echo", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def echo():
        return {"auth": request.headers.get("Authorization"), "x": request.headers.get("X-Extra")}

    client = AuthenticatedClient(app.test_client(), {"Authorization": "Bearer t"})
    actor = Actor(user=object(), headers={"Authorization": "Bearer t"}, client=client)

    for method in ("get", "post", "put", "patch", "delete"):
        resp = getattr(actor.client, method)("/echo", headers={"X-Extra": "1"})
        assert resp.json == {"auth": "Bearer t", "x": "1"}
    assert client.get("/echo", headers={"Authorization": "other"}).json["auth"] == "other"


def test_query_counter_report_and_assert():
    qc = QueryCounter()
    qc.statements += ["SELECT 1", "SELECT  1", "SELECT 2"]
    assert qc.count == 3
    assert qc.matching("select 2") == ["SELECT 2"]
    assert qc.report().splitlines()[1] == "    2x  SELECT 1"
    qc.assert_at_most(3)
    with pytest.raises(AssertionError, match="expected at most 2 queries, got 3"):
        qc.assert_at_most(2)


def test_query_counter_fixture_counts_only_inside_block(pytester):
    pytester.makeconftest("""
        import pytest
        from sqlalchemy import create_engine

        pytest_plugins = ["buska_core.testing"]

        @pytest.fixture()
        def db_engine():
            return create_engine("sqlite://")
    """)
    pytester.makepyfile("""
        from sqlalchemy import text

        def test_counts(query_counter, db_engine):
            with db_engine.connect() as conn:
                conn.execute(text("SELECT 0"))
                with query_counter() as qc:
                    conn.execute(text("SELECT 1"))
                    conn.execute(text("SELECT 1"))
                conn.execute(text("SELECT 2"))
            assert qc.statements == ["SELECT 1", "SELECT 1"]
    """)
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=1)


def test_query_counter_fixture_requires_db_engine(pytester):
    pytester.makeconftest('pytest_plugins = ["buska_core.testing"]')
    pytester.makepyfile("def test_x(query_counter):\n    pass\n")
    result = pytester.runpytest()
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*fixture 'db_engine' not found*"])


def test_require_test_database(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'app_test'}")
    require_test_database(engine, str(tmp_path / "app_test"))
    with pytest.raises(RuntimeError, match="Refusing to run"):
        require_test_database(engine, "buska_test")


def test_require_test_database_hides_password():
    engine = SimpleNamespace(url=make_url("postgresql://u:secret@localhost/buska_db"))
    with pytest.raises(RuntimeError) as exc:
        require_test_database(engine, "buska_test")  # type: ignore[arg-type]
    assert "secret" not in str(exc.value)
    assert "'buska_db'" in str(exc.value)
