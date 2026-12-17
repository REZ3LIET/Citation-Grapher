"""One folder and one SQLite database per run, so separate runs cannot affect each other."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock, Timeout
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from ..models import Base, RejectedAbstract, RunRecord


SCHEMA_VERSION = 1
DATABASE_NAME = "state.db"


class StoreError(RuntimeError):
    pass


class RunBusy(StoreError):
    """Another process is already working on this run."""


class RunStore:
    """The saved state of one run. The folder name is the run ID."""

    def __init__(self, run_dir: Path, *, create: bool = False):
        self.run_dir = Path(run_dir)
        self.run_id = self.run_dir.name
        path = self.run_dir / DATABASE_NAME
        if create:
            self.run_dir.mkdir(parents=True, exist_ok=True)
        elif not path.is_file():
            raise StoreError(f"No saved run in {self.run_dir}")
        self.engine = create_engine(
            f"sqlite:///{path}", connect_args={"check_same_thread": False, "timeout": 30},
        )

        @event.listens_for(self.engine, "connect")
        def _set_pragmas(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

        with self.engine.begin() as connection:
            version = connection.execute(text("PRAGMA user_version")).scalar()
            if version == 0 and create:
                Base.metadata.create_all(connection)
                connection.execute(text(f"PRAGMA user_version={SCHEMA_VERSION}"))
            elif version == SCHEMA_VERSION:
                RejectedAbstract.__table__.create(connection, checkfirst=True)  # runs made before it existed
            else:
                raise StoreError(
                    f"{path} uses format {version}; this version of citation-grapher reads format {SCHEMA_VERSION}"
                )
        self.sessions = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        self._lock = FileLock(self.run_dir / ".lock")

    def run(self, session: Session) -> RunRecord:
        record = session.get(RunRecord, self.run_id)
        if record is None:
            raise StoreError(f"No saved run in {self.run_dir}")
        return record

    @contextmanager
    def exclusive(self, timeout: float = 1.0):
        """Hold the run for this process. The lock disappears if the process dies.

        The short wait covers a `status` command, which takes the lock for an instant.
        """
        try:
            self._lock.acquire(timeout=timeout)
        except Timeout as exc:
            raise RunBusy(f"Run {self.run_id} is already being processed") from exc
        try:
            yield self
        finally:
            self._lock.release()

    @property
    def busy(self) -> bool:
        try:
            with self.exclusive(timeout=0):
                return False
        except RunBusy:
            return True

    def close(self) -> None:
        self.engine.dispose()
