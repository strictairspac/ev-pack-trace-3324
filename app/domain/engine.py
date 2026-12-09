from collections import Counter

from .features import bounded, latest


def evaluate(query, records, policy, context):
    minimum_range = bounded(query.get("minimum_range", 0), "标称续航", 0, 1500)
    maximum_price = bounded(query.get("maximum_price", 999999), "报价", 1, 999999)
    as_of = bounded(query.get("observed_at"), "查询时刻", 0, 10**8)
    minimum_health = bounded(query.get("minimum_health_bp", 0), "健康基点", 0, 10000)
    limit = bounded(query.get("limit", policy["keep"]), "条数", 1, policy["keep"])
    review = query.get("allow_review", False)
    if type(review) is not bool:
        raise ValueError("复测选项须为布尔值")
    kept, reasons = [], Counter()
    for row in records:
        if row.get("status") != "listed":
            continue
        try:
            price = bounded(row.get("price"), "报价", 1, 999999)
            declared = bounded(row.get("range_km"), "标称续航", 1, 1500)
        except ValueError:
            reasons["bad_listing"] += 1
            continue
        if declared < minimum_range or price > maximum_price:
            reasons["listing_filter"] += 1
            continue
        feature, warnings = latest(row.get("readings"), as_of, policy)
        if feature is None:
            reasons.update(warnings)
            if review:
                item = {"id": row["id"], "model": row["model"], "price": price, "result": "inspection_required",
                        "distance_estimate_km": None, "warnings": warnings, "feature": None}
                kept.append((1, 0, price, row["id"], item))
            continue
        real = declared * feature.health // 10000
        if feature.health < minimum_health or real < minimum_range:
            reasons["measurement_filter"] += 1
            continue
        item = {"id": row["id"], "model": row["model"], "price": price, "result": "ready_to_review",
                "distance_estimate_km": real, "warnings": warnings,
                "feature": {"schema": feature.version, "sequence": feature.sequence, "health_bp": feature.health,
                            "samples": feature.samples, "age": as_of - feature.captured, "station": feature.station}}
        kept.append((0, -feature.health, price, row["id"], item))
    kept.sort(key=lambda row: row[:-1])
    return {"items": [entry[-1] for entry in kept[:limit]], "excluded": dict(reasons), "feature_policy": policy["version"]}
