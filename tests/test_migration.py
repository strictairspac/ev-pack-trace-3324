import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.access import Actor
from app.service import CatalogService
from tests.support import PUBLISHER, nonempty_example

VIEWER = Actor("legacy-viewer", "viewer")


class SchemaMigrationTests(unittest.TestCase):
    def test_v1_database_migrates_and_keeps_feedback_counts(self):
        temporary = tempfile.TemporaryDirectory(prefix="catalog-migrate-")
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "catalog.sqlite3"

        catalog = CatalogService(path)
        generation = catalog.seed()["generation"]
        query, expected = nonempty_example()
        result = catalog.search(VIEWER, query, observe=True)
        catalog.add_feedback(VIEWER, {
            "impression_id": result["impression_id"], "item_id": expected, "event": "selected"})
        summary_before = catalog.shift_summary(PUBLISHER)

        # 回退到 v1 的 responses 结构与版本号，模拟旧版本写出的库。
        with sqlite3.connect(path) as raw:
            raw.execute("PRAGMA user_version=1")
            raw.execute("ALTER TABLE responses RENAME TO responses_v2")
            raw.execute(
                "CREATE TABLE responses (impression TEXT NOT NULL, item TEXT NOT NULL,"
                "event TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                "PRIMARY KEY (impression, item, event))")
            raw.execute(
                "INSERT INTO responses(impression,item,event,created) "
                "SELECT impression,item,event,created FROM responses_v2")
            raw.execute("DROP TABLE responses_v2")

        migrated = CatalogService(path)
        self.assertEqual(migrated.status()["generation"], generation)
        summary_after = migrated.shift_summary(PUBLISHER)
        self.assertFalse(summary_after["frozen"])
        self.assertEqual(summary_after["impressions"], summary_before["impressions"])
        self.assertEqual(summary_after["events"], summary_before["events"])
        self.assertEqual(summary_after["events"]["selected"], 1)

        # 迁移后新写入的反馈走新列，汇总继续正确。
        again = migrated.search(VIEWER, query, observe=True)
        migrated.add_feedback(VIEWER, {
            "impression_id": again["impression_id"], "item_id": expected, "event": "completed"})
        final = migrated.shift_summary(PUBLISHER)
        self.assertEqual(final["events"],
                         {"selected": 1, "completed": 1, "rejected": 0, "opened": 0})


if __name__ == "__main__":
    unittest.main()
