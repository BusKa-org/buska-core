import os
import threading
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Column, Integer, String, UniqueConstraint, create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from buska_core.exceptions import ConflictError
from buska_core.transaction import lock_rows, transactional


class Base(DeclarativeBase):
    pass


class Widget(Base):
    __tablename__ = "widgets"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)

    __table_args__ = (UniqueConstraint("name"),)


@pytest.fixture()
def session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    return factory()


def test_commits_on_success(session):
    with transactional(session):
        session.add(Widget(name="a"))

    assert session.query(Widget).count() == 1


def test_rolls_back_and_raises_conflict_on_integrity_error(session):
    session.add(Widget(name="a"))
    session.commit()

    with pytest.raises(ConflictError):
        with transactional(session):
            session.add(Widget(name="a"))
            session.flush()

    assert session.query(Widget).count() == 1


def test_rolls_back_and_reraises_on_other_errors(session):
    with pytest.raises(ValueError):
        with transactional(session):
            session.add(Widget(name="b"))
            raise ValueError("boom")

    assert session.query(Widget).count() == 0


def test_lock_rows_selects_for_no_key_update_in_order_and_skips_none():
    session = MagicMock()

    lock_rows(session, (Widget.id, 2), (Widget.id, None), (Widget.id, 1))

    sql = [
        str(c.args[0].compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        for c in session.execute.call_args_list
    ]
    assert len(sql) == 2
    assert all(s.endswith("FOR NO KEY UPDATE") for s in sql)
    assert "widgets.id = 2" in sql[0] and "widgets.id = 1" in sql[1]


def test_lock_rows_blocks_second_writer_until_commit_on_postgres():
    url = os.getenv("BUSKA_CORE_TEST_DATABASE_URL") or pytest.skip("no PostgreSQL URL")
    engine = create_engine(url)
    try:
        engine.connect().close()
    except OperationalError:
        pytest.skip("PostgreSQL not reachable")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as setup:
            setup.add(Widget(id=1, name="a"))
            setup.commit()

        acquired = threading.Event()

        def contender():
            with Session(engine) as s:
                lock_rows(s, (Widget.id, 1))
                acquired.set()
                s.commit()

        with Session(engine) as holder:  # closing releases the lock even if an assert fails
            lock_rows(holder, (Widget.id, 1))
            t = threading.Thread(target=contender)
            t.start()
            assert not acquired.wait(0.5), "second session should block on the row lock"
            holder.commit()
        t.join(timeout=10)
        assert acquired.is_set()
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
