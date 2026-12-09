from .features import bounded, latest, normalize


def apply(command, payload, records, policy, context):
    current = next((row for row in records if row["id"] == payload.get("id")), None)
    if current is None:
        raise ValueError("未知车辆")
    revision = current.get("revision", 1)
    if bounded(payload.get("revision"), "目录修订", 1, 10**8) != revision:
        raise ValueError("目录已经修订")
    updated = {**current, "revision": revision + 1}
    if command == "record_inspection":
        raw = payload.get("reading")
        normalized = normalize(raw, policy)
        if normalized is None:
            raise ValueError("登记工位尚未支持这个检测格式")
        at = bounded(payload.get("received_at"), "到件时刻", 0, 10**8)
        if at < normalized.captured:
            raise ValueError("到件时间早于采样时间")
        history = [row for row in current["readings"] if isinstance(row, dict)]
        if any(type(row.get("sequence")) is int and row["sequence"] >= normalized.sequence for row in history):
            raise ValueError("迟到或重复摘要不能覆盖较新序列")
        if any(type(row.get("captured")) is int and row["captured"] > normalized.captured for row in history):
            raise ValueError("观测时间不能倒退")
        updated["readings"] = [*history[-63:], raw]
    elif command in ("hold_listing", "restore_listing"):
        state = "held" if command == "hold_listing" else "listed"
        if state == current.get("status"):
            raise ValueError("车辆已处于该试车状态")
        if state == "listed":
            at = bounded(payload.get("observed_at"), "复核时刻", 0, 10**8)
            checked, _ = latest(current["readings"], at, policy)
            if checked is None:
                raise ValueError("需要可信检测才能恢复试车")
        updated["status"] = state
    else:
        raise ValueError("不支持该检测操作")
    return {"changes": [updated], "response": {"id": updated["id"], "revision": updated["revision"],
            "status": updated["status"], "readings": len(updated["readings"])}}
