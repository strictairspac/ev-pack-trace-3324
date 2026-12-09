"""规模与性能验证（需求：20 万曝光、60 万反馈，交班回读 p95 ≤ 900ms，峰值内存 ≤ 320MiB）。

用法：python3 tools/benchmark_shifts.py [--impressions N] [--responses M]
仅使用标准库。RSS 通过 /proc 读取，计时包含完整的 service 事务开销。
"""
import argparse
import json
import os
import resource
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.access import Actor  # noqa: E402
from app.domain.contracts import DEMOS  # noqa: E402
from app.service import CatalogService  # noqa: E402

PUBLISHER = Actor("bench-publisher", "publisher")
VIEWER = Actor("bench-viewer", "viewer")
EVENTS = ("selected", "completed", "rejected", "opened")


def rss_mib():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--impressions", type=int, default=200_000)
    parser.add_argument("--responses", type=int, default=600_000)
    parser.add_argument("--reads", type=int, default=200)
    args = parser.parse_args()

    workdir = tempfile.TemporaryDirectory(prefix="shift-bench-")
    db_path = Path(workdir.name) / "bench.sqlite3"
    catalog = CatalogService(db_path)
    generation = catalog.seed()["generation"]
    query, expected = next((q, item) for q, item in DEMOS if item is not None)
    item_ids = [item["id"] for item in catalog.search(VIEWER, query)["items"]]

    baseline_rss = rss_mib()
    print(f"基线 RSS: {baseline_rss:.1f} MiB；开始写入 {args.impressions:,} 条曝光 …")

    # 分批写入，单事务保持小而短，避免客户端持有大对象。
    batch = 5_000
    created = 0
    write_start = time.perf_counter()
    while created < args.impressions:
        with catalog.store.transaction(write=True) as db:
            for _ in range(min(batch, args.impressions - created)):
                db.execute(
                    "INSERT INTO impressions(id,actor,generation,ids) VALUES (?,?,?,?)",
                    (os.urandom(16).hex(), "bench-viewer", generation, json.dumps(item_ids)))
                created += 1
    print(f"曝光写入完成，用时 {time.perf_counter() - write_start:.1f}s，RSS {rss_mib():.1f} MiB")

    remaining = args.responses
    resp_start = time.perf_counter()
    offset = 0
    while remaining:
        with catalog.store.transaction(write=True) as db:
            rows = db.execute(
                "SELECT id, substr(created,1,10) AS day FROM impressions ORDER BY id LIMIT ? OFFSET ?",
                (batch, offset)).fetchall()
            if not rows:
                break
            for index, row in enumerate(rows):
                for event in EVENTS:
                    if remaining == 0:
                        break
                    db.execute(
                        "INSERT OR IGNORE INTO responses(impression,item,event,shift_day) "
                        "VALUES (?,?,?,?)",
                        (row["id"], item_ids[index % len(item_ids)], event, row["day"]))
                    remaining -= 1
            offset += len(rows)
    assert remaining == 0, "impressions exhausted before all responses were written"
    print(f"反馈写入完成，用时 {time.perf_counter() - resp_start:.1f}s，RSS {rss_mib():.1f} MiB")

    # 实时汇总（未交班）
    live_start = time.perf_counter()
    live = catalog.shift_summary(PUBLISHER)
    live_ms = (time.perf_counter() - live_start) * 1000
    assert live["impressions"] == args.impressions, live
    assert live["event_total"] == args.responses, live

    close_start = time.perf_counter()
    closed = catalog.handover(PUBLISHER, {}, "benchmark-close")
    close_ms = (time.perf_counter() - close_start) * 1000
    assert closed["frozen"] and closed["impressions"] == args.impressions

    durations = []
    for _ in range(args.reads):
        start = time.perf_counter()
        reread = catalog.shift_summary(VIEWER)
        durations.append((time.perf_counter() - start) * 1000)
        assert reread["checksum"] == closed["checksum"]
    durations.sort()
    p50 = durations[len(durations) // 2]
    p95 = durations[int(0.95 * len(durations)) - 1]
    peak_rss = rss_mib()

    report = {
        "impressions": args.impressions,
        "responses": args.responses,
        "live_summary_ms": round(live_ms, 2),
        "handover_close_ms": round(close_ms, 2),
        "readback_p50_ms": round(p50, 2),
        "readback_p95_ms": round(p95, 2),
        "readback_sla_p95_ms": 900,
        "peak_rss_mib": round(peak_rss, 1),
        "memory_sla_mib": 320,
        "frozen_events": closed["events"],
        "p95_pass": p95 <= 900,
        "memory_pass": peak_rss <= 320,
        "db_size_mib": round(db_path.stat().st_size / 1024 / 1024, 1),
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not (report["p95_pass"] and report["memory_pass"]):
        sys.exit(1)


if __name__ == "__main__":
    main()
