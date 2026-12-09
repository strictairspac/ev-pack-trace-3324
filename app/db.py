import sqlite3
from contextlib import contextmanager
from pathlib import Path

from app.errors import Unavailable
from app.schema import SCHEMA, VERSION


def _migrate_one_to_two(db):
    """v1 的 responses 没有 shift_day：按所属曝光的 UTC 日期回填后重建表。"""
    db.execute("ALTER TABLE responses RENAME TO responses_v1")
    db.execute(
        "CREATE TABLE responses ("
        "impression TEXT NOT NULL REFERENCES impressions(id) ON DELETE CASCADE,"
        "item TEXT NOT NULL, event TEXT NOT NULL, shift_day TEXT NOT NULL,"
        "created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,"
        "PRIMARY KEY (impression, item, event))")
    db.execute(
        "INSERT INTO responses(impression,item,event,shift_day,created) "
        "SELECT old.impression, old.item, old.event, substr(impressions.created,1,10), old.created "
        "FROM responses_v1 AS old JOIN impressions ON impressions.id=old.impression")
    db.execute("DROP TABLE responses_v1")
    db.execute("CREATE INDEX response_day_event ON responses(shift_day, event)")


class Store:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=4)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=4000")
        return db

    def initialize(self):
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with self.transaction(write=True, prepare=True) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > VERSION:
                raise Unavailable("Database was written by a newer version")
            if version != VERSION:
                if version == 1:
                    _migrate_one_to_two(db)
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute(f"PRAGMA user_version={VERSION}")

    @contextmanager
    def transaction(self, write=False, prepare=False):
        try:
            db = self.connect()
        except sqlite3.Error as error:
            raise Unavailable("Database cannot be opened") from error
        try:
            if prepare:
                db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except sqlite3.OperationalError as error:
            db.rollback()
            raise Unavailable("Database is busy or unavailable") from error
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def check(self):
        with self.transaction() as db:
            db.execute("SELECT 1 FROM live").fetchone()
            return db.execute("PRAGMA journal_mode").fetchone()[0]
