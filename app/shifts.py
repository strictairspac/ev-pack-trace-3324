"""当班试车汇总与交班快照。

汇总以自然日（UTC，与 ``CURRENT_TIMESTAMP`` 一致）为界，跨越所有发布代次，
因此中途换版或回退筛选规则都不会让当天已发生的曝光与试用消失。
去重、归属和“未曝光条目不可反馈”由 impressions/responses 的约束与
``feedback.record`` 保证，这里只做聚合。交班时把计数冻结进 shift_summaries，
之后的换版、回退和迟到反馈都不能改写冻结值。
"""
from datetime import date

from app.errors import Missing
from app.jsoncodec import digest, dump, load

EVENT_NAMES = ("selected", "completed", "rejected", "opened")


def shift_day(value=None):
    if value is None:
        return date.today().isoformat()
    if not isinstance(value, str) or len(value) != 10:
        raise _bad_day()
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise _bad_day() from error
    if parsed.isoformat() != value:
        raise _bad_day()
    return value


def _bad_day():
    from app.errors import BusinessError

    return BusinessError("shift_date must be a YYYY-MM-DD calendar day")


def _day_clause():
    return "substr(impressions.created,1,10)=?"


def _impression_totals(db, day):
    row = db.execute(
        "SELECT COUNT(*) AS impressions,"
        "       COALESCE(SUM((SELECT COUNT(*) FROM json_each(impressions.ids))),0) AS item_exposures,"
        "       COALESCE(SUM(CASE WHEN json_array_length(impressions.ids)>0 THEN 1 ELSE 0 END),0) AS nonempty "
        f"FROM impressions WHERE {_day_clause()}",
        (day,),
    ).fetchone()
    distinct = db.execute(
        "SELECT COUNT(DISTINCT exposed.value) FROM impressions, json_each(impressions.ids) AS exposed "
        f"WHERE {_day_clause()}",
        (day,),
    ).fetchone()[0]
    return row["impressions"], row["item_exposures"], row["nonempty"], distinct


def _event_totals(db, day):
    totals = {event: 0 for event in EVENT_NAMES}
    # 单遍覆盖索引扫描（shift_day, event），不把 60 万行反馈拉进应用内存。
    rows = db.execute(
        "SELECT event, COUNT(*) AS total FROM responses WHERE shift_day=? GROUP BY event",
        (day,),
    )
    for row in rows:
        if row["event"] in totals:
            totals[row["event"]] = row["total"]
    return totals


def _generation_totals(db, day):
    return [row[0] for row in db.execute(
        "SELECT DISTINCT generation FROM impressions "
        f"WHERE {_day_clause()} ORDER BY generation", (day,))]


def live_summary(db, day=None):
    """当班实时汇总：读固定快照，任何并发写入都不会让它看到半个事务。"""
    day = shift_day(day)
    impressions, item_exposures, nonempty, distinct = _impression_totals(db, day)
    events = _event_totals(db, day)
    from app.releases import active

    current = active(db)
    return {
        "shift_date": day,
        "frozen": False,
        "impressions": impressions,
        "item_exposures": item_exposures,
        "distinct_exposed_items": distinct,
        "nonempty_impressions": nonempty,
        "events": events,
        "event_total": sum(events.values()),
        "generations": _generation_totals(db, day),
        "active_generation": current["generation"] if current else 0,
    }


def _checksum(day, totals):
    return digest({"shift_date": day, **{key: totals[key] for key in sorted(totals)}})


def _frozen_payload(row):
    events = {event: row[event] for event in EVENT_NAMES}
    return {
        "shift_date": row["shift_date"],
        "frozen": True,
        "impressions": row["impressions"],
        "item_exposures": row["item_exposures"],
        "distinct_exposed_items": row["distinct_exposed_items"],
        "nonempty_impressions": row["nonempty_impressions"],
        "events": events,
        "event_total": row["responses_total"],
        "generations": load(row["generations"]),
        "late_feedback": row["late_feedback"],
        "checksum": row["checksum"],
        "closed_at": row["created"],
        "closed_by": row["actor"],
    }


def frozen_summary(db, day=None):
    day = shift_day(day)
    row = db.execute("SELECT * FROM shift_summaries WHERE shift_date=?", (day,)).fetchone()
    if row is None:
        raise Missing("No handover snapshot exists for this shift date")
    payload = _frozen_payload(row)
    if _checksum(day, _stored_totals(row)) != row["checksum"]:
        from app.errors import Conflict

        raise Conflict("Stored handover snapshot does not match its checksum",
                       details={"shift_date": day})
    return payload


def _stored_totals(row):
    return {
        "impressions": row["impressions"],
        "item_exposures": row["item_exposures"],
        "distinct_exposed_items": row["distinct_exposed_items"],
        "nonempty_impressions": row["nonempty_impressions"],
        "event_total": row["responses_total"],
        **{event: row[event] for event in EVENT_NAMES},
        "generations": load(row["generations"]),
    }


def handover(db, actor, day=None):
    """冻结当班汇总。重复交班只回读既有快照，绝不重算覆盖。"""
    day = shift_day(day)
    existing = db.execute("SELECT * FROM shift_summaries WHERE shift_date=?", (day,)).fetchone()
    if existing is not None:
        return {**_frozen_payload(existing), "already_closed": True}

    impressions, item_exposures, nonempty, distinct = _impression_totals(db, day)
    events = _event_totals(db, day)
    generations = _generation_totals(db, day)
    totals = {
        "impressions": impressions,
        "item_exposures": item_exposures,
        "distinct_exposed_items": distinct,
        "nonempty_impressions": nonempty,
        "event_total": sum(events.values()),
        **events,
        "generations": generations,
    }
    checksum = _checksum(day, totals)
    db.execute(
        "INSERT INTO shift_summaries(shift_date,impressions,item_exposures,distinct_exposed_items,"
        "nonempty_impressions,selected,completed,rejected,opened,generations,responses_total,"
        "late_feedback,checksum,actor) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (day, impressions, item_exposures, distinct, nonempty,
         events["selected"], events["completed"], events["rejected"], events["opened"],
         dump(generations), sum(events.values()), 0, checksum, actor))
    row = db.execute("SELECT * FROM shift_summaries WHERE shift_date=?", (day,)).fetchone()
    return {**_frozen_payload(row), "already_closed": False}


def _current_response_count(db, day):
    return db.execute(
        "SELECT COUNT(*) FROM responses WHERE shift_day=?", (day,),
    ).fetchone()[0]


def refresh_late_feedback(db, day):
    """交班后到达的反馈只计入迟到栏，不改动冻结的四项汇总。"""
    row = db.execute("SELECT * FROM shift_summaries WHERE shift_date=?", (day,)).fetchone()
    if row is None:
        return 0
    late = max(0, _current_response_count(db, day) - row["responses_total"])
    if late != row["late_feedback"]:
        db.execute("UPDATE shift_summaries SET late_feedback=? WHERE shift_date=?", (late, day))
    return late
