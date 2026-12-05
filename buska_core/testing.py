"""pytest plugin shared by BusKá backends: ``pytest_plugins = ["buska_core.testing"]``.

The ``query_counter`` fixture needs the app to define a ``db_engine`` fixture
returning its SQLAlchemy ``Engine`` (e.g. ``return _db.engine``).
"""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine


class AuthenticatedClient:
    def __init__(self, flask_client: Any, default_headers: dict[str, str]):
        self._client = flask_client
        self._default_headers = dict(default_headers)

    def _merge(self, headers: dict[str, str] | None) -> dict[str, str]:
        merged = dict(self._default_headers)
        if headers:
            merged.update(headers)
        return merged

    def get(self, *a: Any, headers: dict[str, str] | None = None, **kw: Any) -> Any:
        return self._client.get(*a, headers=self._merge(headers), **kw)

    def post(self, *a: Any, headers: dict[str, str] | None = None, **kw: Any) -> Any:
        return self._client.post(*a, headers=self._merge(headers), **kw)

    def put(self, *a: Any, headers: dict[str, str] | None = None, **kw: Any) -> Any:
        return self._client.put(*a, headers=self._merge(headers), **kw)

    def patch(self, *a: Any, headers: dict[str, str] | None = None, **kw: Any) -> Any:
        return self._client.patch(*a, headers=self._merge(headers), **kw)

    def delete(self, *a: Any, headers: dict[str, str] | None = None, **kw: Any) -> Any:
        return self._client.delete(*a, headers=self._merge(headers), **kw)


@dataclass
class Actor:
    user: Any
    headers: dict[str, str]
    client: AuthenticatedClient


class QueryCounter:
    """Makes N+1 an assertion: the failure message shows the repeated SQL."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    @property
    def count(self) -> int:
        return len(self.statements)

    def matching(self, fragment: str) -> list[str]:
        needle = fragment.lower()
        return [s for s in self.statements if needle in s.lower()]

    def report(self) -> str:
        # Most repeated statement first: that's almost always the N+1.
        if not self.statements:
            return "(no queries captured)"
        counts: dict[str, int] = {}
        for stmt in self.statements:
            normalised = " ".join(stmt.split())
            counts[normalised] = counts.get(normalised, 0) + 1
        lines = [f"{self.count} queries:"]
        for stmt, n in sorted(counts.items(), key=lambda kv: -kv[1]):
            lines.append(f"  {n:>3}x  {stmt[:160]}")
        return "\n".join(lines)

    def assert_at_most(self, expected: int) -> None:
        # Explicit raise, not `assert`: `python -O` would strip it and pass silently.
        if self.count > expected:
            raise AssertionError(
                f"expected at most {expected} queries, got {self.count}\n{self.report()}"
            )


@pytest.fixture()
def query_counter(
    db_engine: Engine,
) -> Callable[[], AbstractContextManager[QueryCounter]]:
    """Counts queries inside an explicit ``with`` block only, since fixture setup emits SQL too.

    with query_counter() as qc:
        client.get("/api/v1/things")
    qc.assert_at_most(5)
    """

    @contextmanager
    def _counter() -> Iterator[QueryCounter]:
        counter = QueryCounter()

        def _on_execute(conn, cursor, statement, parameters, context, executemany):
            counter.statements.append(statement)

        event.listen(db_engine, "before_cursor_execute", _on_execute)
        try:
            yield counter
        finally:
            # The engine is shared across the session; a leaked listener would taint every later test.
            event.remove(db_engine, "before_cursor_execute", _on_execute)

    return _counter


def require_test_database(engine: Engine, expected_name: str) -> None:
    """Abort unless the engine really targets ``expected_name``.

    Call it before ``create_all``/``drop_all``. It checks ``engine.url``, not the
    app config, because a mismatch between the two once wiped a dev database.
    """
    name = engine.url.database or ""
    if name != expected_name:
        raise RuntimeError(
            f"Refusing to run the test suite against {name!r}: it is not the test "
            f"database ({expected_name!r}). Engine target: "
            f"{engine.url.render_as_string(hide_password=True)}."
        )
