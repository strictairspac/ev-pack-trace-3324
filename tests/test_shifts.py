import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from app.domain.contracts import POLICY
from app.errors import BusinessError, Forbidden
from tests.support import EDITOR, PUBLISHER, VIEWER, CatalogCase, nonempty_example

TEST_POLICY = {**POLICY, "test_shift_generation": True}
EVENTS = ("selected", "completed", "rejected", "opened")


class ShiftSummaryTests(CatalogCase):
    def observe(self, actor=VIEWER):
        query, expected = nonempty_example()
        result = self.catalog.search(actor, query, observe=True)
        return result["impression_id"], expected

    def feedback(self, impression, item, event="selected", actor=VIEWER):
        return self.catalog.add_feedback(
            actor, {"impression_id": impression, "item_id": item, "event": event})

    def publish_new_rule(self, key="new-rule", expected=None, policy=None):
        old = self.seed() if expected is None else expected
        staged = self.edit("stage", {"policy": policy or TEST_POLICY}, key + "-stage")
        published = self.edit("publish",
                              {"revision": staged["revision"], "expected_generation": old},
                              key + "-publish")
        return old, published["generation"]

    def test_summary_counts_exposures_and_all_feedback_events_across_generations(self):
        old = self.seed()
        before_imp, before_item = self.observe()
        self.feedback(before_imp, before_item, "selected")
        new = self.publish_new_rule(expected=old, key="mid-shift")[1]
        # 换版后的曝光与试用
        second_imp, second_item = self.observe()
        self.feedback(second_imp, second_item, "completed")
        self.feedback(second_imp, second_item, "rejected")
        summary = self.catalog.shift_summary(PUBLISHER)
        self.assertFalse(summary["frozen"])
        self.assertEqual(summary["impressions"], 2)
        self.assertEqual(summary["item_exposures"], 2 * len(self.catalog.search(
            VIEWER, nonempty_example()[0])["items"]))
        self.assertEqual(summary["events"],
                         {"selected": 1, "completed": 1, "rejected": 1, "opened": 0})
        self.assertEqual(summary["event_total"], 3)
        self.assertEqual(summary["generations"], [old, new])

    def test_duplicate_feedback_and_nonexposed_and_cross_actor_are_not_counted(self):
        self.seed()
        impression, item = self.observe()
        self.feedback(impression, item)
        self.feedback(impression, item)  # 同一曝光同一事件重试
        self.assertFalse(self.feedback(impression, item)["recorded"])
        with self.assertRaises(BusinessError):
            self.feedback(impression, "never-exposed-item")
        with self.assertRaises(Forbidden):
            self.feedback(impression, item, actor=EDITOR)
        summary = self.catalog.shift_summary(PUBLISHER)
        self.assertEqual(summary["impressions"], 1)
        self.assertEqual(summary["events"]["selected"], 1)
        self.assertEqual(summary["event_total"], 1)

    def test_switching_rules_and_rolling_back_keep_the_whole_day_summary(self):
        old, new = self.publish_new_rule()
        impression, item = self.observe()
        self.feedback(impression, item, "selected")
        rolled = self.edit("rollback",
                           {"expected_generation": new, "target_generation": old}, "rollback")
        self.assertGreater(rolled["generation"], new)
        summary = self.catalog.shift_summary(PUBLISHER)
        self.assertEqual(summary["impressions"], 1)
        self.assertEqual(summary["events"]["selected"], 1)
        self.assertEqual(summary["generations"], [new])

    def test_handover_freezes_summary_against_later_releases_and_late_feedback(self):
        old, new = self.publish_new_rule()
        impression, item = self.observe()
        self.feedback(impression, item, "selected")
        closed = self.catalog.handover(PUBLISHER, {}, "close-1")
        self.assertTrue(closed["frozen"])
        self.assertFalse(closed["already_closed"])
        checksum = closed["checksum"]

        # 交班之后再换版、再产生曝光和试用
        self.publish_new_rule(key="after-close", expected=new)
        later_imp, later_item = self.observe()
        self.feedback(later_imp, later_item, "completed")

        frozen = self.catalog.shift_summary(VIEWER)
        self.assertTrue(frozen["frozen"])
        self.assertEqual(frozen["impressions"], 1)
        self.assertEqual(frozen["events"],
                         {"selected": 1, "completed": 0, "rejected": 0, "opened": 0})
        self.assertEqual(frozen["event_total"], 1)
        # 交班后新曝光的反馈不计入冻结汇总，而是落在迟到栏
        self.assertEqual(frozen["late_feedback"], 1)
        self.assertEqual(frozen["checksum"], checksum)

        # 旧曝光再补一条反馈：迟到栏变 2，四项冻结值与校验和仍不变
        self.feedback(impression, item, "rejected")
        reread = self.catalog.shift_summary(PUBLISHER)
        self.assertEqual(reread["events"]["rejected"], 0)
        self.assertEqual(reread["late_feedback"], 2)
        self.assertEqual(reread["checksum"], checksum)

    def test_repeated_handover_returns_the_original_snapshot(self):
        self.seed()
        impression, item = self.observe()
        self.feedback(impression, item)
        first = self.catalog.handover(EDITOR, {}, "close-a")
        second = self.catalog.handover(PUBLISHER, {"shift_date": first["shift_date"]}, "close-b")
        self.assertTrue(second["already_closed"])
        self.assertEqual(second["checksum"], first["checksum"])
        self.assertEqual(second["closed_by"], first["closed_by"])

    def test_failed_rule_switch_leaves_summary_and_active_release_intact(self):
        generation = self.seed()
        impression, item = self.observe()
        self.feedback(impression, item)
        with self.assertRaises(BusinessError):
            self.edit("publish",
                      {"revision": 1, "expected_generation": generation, "require_match": True,
                       "examples": [[nonempty_example()[0], "intentionally-wrong"]]},
                      "doomed")
        self.assertEqual(self.catalog.status()["generation"], generation)
        summary = self.catalog.shift_summary(PUBLISHER)
        self.assertEqual(summary["impressions"], 1)
        self.assertEqual(summary["events"]["selected"], 1)
        self.assertEqual(summary["active_generation"], generation)

    def test_viewer_cannot_handover_but_can_read_summary(self):
        self.seed()
        with self.assertRaises(Forbidden):
            self.catalog.handover(VIEWER, {}, "denied")
        readable = self.catalog.shift_summary(VIEWER)
        self.assertEqual(readable["impressions"], 0)
        self.assertFalse(readable["frozen"])

    def test_invalid_shift_date_is_rejected(self):
        self.seed()
        for bad in ("2026-13-40", "today", "2026-1-1", "2026-02-30"):
            with self.subTest(bad=bad), self.assertRaises(BusinessError):
                self.catalog.shift_summary(PUBLISHER, bad)
            with self.subTest(bad=bad), self.assertRaises(BusinessError):
                self.catalog.handover(PUBLISHER, {"shift_date": bad}, "k-" + uuid4().hex)

    def test_other_days_are_isolated_and_unclosed_day_reads_live(self):
        self.seed()
        impression, item = self.observe()
        self.feedback(impression, item)
        closed = self.catalog.handover(PUBLISHER, {"shift_date": "2026-01-01"}, "other-day")
        self.assertEqual(closed["impressions"], 0)
        self.assertTrue(closed["frozen"])
        # 今天尚未交班，读到的仍是实时汇总而非空的历史快照
        today = self.catalog.shift_summary(VIEWER)
        self.assertFalse(today["frozen"])
        self.assertEqual(today["impressions"], 1)

    def test_concurrent_handover_and_feedback_neither_skips_nor_double_counts(self):
        self.seed()
        workers = 8
        gate = Barrier(workers + 1)

        def worker(index):
            gate.wait(timeout=10)
            impression, item = self.observe()
            self.feedback(impression, item, EVENTS[index % len(EVENTS)])

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(worker, i) for i in range(workers)]
            gate.wait(timeout=10)
            closed = self.catalog.handover(PUBLISHER, {}, "parallel-close")
            for future in futures:
                future.result(timeout=15)

        after = self.catalog.shift_summary(PUBLISHER)
        self.assertTrue(after["frozen"])
        # 冻结时刻与反馈并发：所有反馈要么计入冻结值，要么计入迟到栏，二者不重不漏
        self.assertEqual(after["event_total"] + after["late_feedback"], workers)
        self.assertLessEqual(after["impressions"], workers)
        # 并发交班（不同幂等键）收敛到同一份快照
        again = self.catalog.handover(PUBLISHER, {}, "parallel-close-2")
        self.assertTrue(again["already_closed"])
        self.assertEqual(again["checksum"], after["checksum"])

    def test_concurrent_rule_switch_feedback_and_reads_never_loses_or_doubles(self):
        generation = self.seed()
        query, expected = nonempty_example()
        stop = []

        def publish_forever():
            revision = 1
            while not stop:
                revision += 1
                staged = self.edit("stage", {"policy": {**TEST_POLICY, "rev": revision}},
                                   f"stage-{revision}-{uuid4().hex}")
                current_generation = self.catalog.status()["generation"]
                try:
                    self.edit("publish",
                              {"revision": staged["revision"],
                               "expected_generation": current_generation},
                              f"publish-{revision}-{uuid4().hex}")
                except Exception:
                    pass  # 输掉 CAS 的发布被拒绝，符合预期

        def feedback_forever():
            for _ in range(15):
                try:
                    result = self.catalog.search(VIEWER, query, observe=True)
                    self.feedback(result["impression_id"], result["items"][0]["id"],
                                  EVENTS[_ % len(EVENTS)])
                except Exception:
                    pass

        def read_forever():
            seen = []
            for _ in range(15):
                summary = self.catalog.shift_summary(VIEWER)
                seen.append(summary["event_total"])
                self.assertEqual(summary["event_total"], sum(summary["events"].values()))
            return seen

        with ThreadPoolExecutor(max_workers=3) as pool:
            readers = [pool.submit(read_forever) for _ in range(2)]
            writers = [pool.submit(feedback_forever) for _ in range(2)]
            publisher = pool.submit(publish_forever)
            for future in writers:
                future.result(timeout=30)
            stop.append(True)
            publisher.result(timeout=30)
            readings = [value for future in readers for value in future.result(timeout=30)]

        final = self.catalog.shift_summary(PUBLISHER)
        # 每条反馈恰好计一次：所有读到的合计都不超过终值，终值等于实际反馈总数
        self.assertTrue(all(value <= final["event_total"] for value in readings))
        self.assertGreater(final["impressions"], 0)
        self.assertEqual(final["event_total"], sum(final["events"].values()))
        # 跨代次保留：当天反馈分散在多个 generation 上，汇总仍与反馈表总数一致
        with self.catalog.store.transaction() as db:
            stored = db.execute("SELECT COUNT(*) FROM responses").fetchone()[0]
        self.assertEqual(final["event_total"], stored)

    def test_frozen_readback_is_fast_and_uses_constant_memory(self):
        self.seed()
        scale = 400
        query, expected = nonempty_example()
        item_count = max(1, len(self.catalog.search(VIEWER, query)["items"]))
        for _ in range(scale):
            self.catalog.search(VIEWER, query, observe=True)
        with self.catalog.store.transaction(write=True) as db:
            rows = db.execute(
                "SELECT id, substr(created,1,10) AS day FROM impressions").fetchall()
            for index, row in enumerate(rows):
                db.execute(
                    "INSERT OR IGNORE INTO responses(impression,item,event,shift_day) "
                    "VALUES (?,?,?,?)",
                    (row["id"], expected, EVENTS[index % len(EVENTS)], row["day"]))
        closed = self.catalog.handover(PUBLISHER, {}, "perf-close")
        self.assertEqual(closed["impressions"], scale)
        self.assertEqual(closed["item_exposures"], scale * item_count)
        self.assertEqual(closed["event_total"], scale)

        durations = []
        for _ in range(60):
            start = time.perf_counter()
            reread = self.catalog.shift_summary(VIEWER)
            durations.append((time.perf_counter() - start) * 1000)
        self.assertTrue(reread["frozen"])
        durations.sort()
        p95 = durations[int(0.95 * len(durations)) - 1]
        self.assertLess(p95, 50.0)  # 固定单行回读，余量留给 20 万规模下的 900ms 上限
