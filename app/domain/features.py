from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def bounded(value, label, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{label}须为 {lo} 到 {hi} 的整数")
    return value


def basis_points(value, scale):
    if type(value) not in (str, int, float) or len(str(value)) > 20:
        raise ValueError("容量测量格式无效")
    try:
        quantity = Decimal(str(value)) * scale
    except InvalidOperation as error:
        raise ValueError("容量测量格式无效") from error
    if not quantity.is_finite() or not 0 <= quantity <= 10000:
        raise ValueError("容量测量越界")
    return int(quantity.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class Feature:
    version: int
    sequence: int
    captured: int
    samples: int
    health: int
    station: str


def normalize(raw, policy):
    if not isinstance(raw, dict):
        raise ValueError("检测记录须为对象")
    version = bounded(raw.get("schema"), "来源格式", 1, 100)
    if version not in policy["supported"] or version not in (1, 2):
        return None
    sequence = bounded(raw.get("sequence"), "检测序列", 1, 10**8)
    captured = bounded(raw.get("captured"), "观测时间", 0, 10**8)
    samples = bounded(raw.get("samples" if version == 1 else "points"), "采样点", 1, 10000)
    health = basis_points(raw.get("health_percent" if version == 1 else "capacity_ratio"), 100 if version == 1 else 10000)
    station = raw.get("station")
    if not isinstance(station, str) or not 1 <= len(station.strip()) <= 50:
        raise ValueError("检测来源工位无效")
    return Feature(version, sequence, captured, samples, health, station.strip())


def latest(readings, as_of, policy):
    if not isinstance(readings, list):
        return None, ["malformed"]
    valid = []
    reasons = set()
    for row in readings:
        try:
            feature = normalize(row, policy)
        except (ValueError, ArithmeticError):
            reasons.add("malformed")
            continue
        if feature is None:
            reasons.add("unsupported_schema")
        elif feature.captured > as_of:
            reasons.add("future_observation")
        else:
            valid.append(feature)
    valid.sort(key=lambda feature: (-feature.sequence, -feature.captured, feature.station))
    if not valid:
        return None, sorted(reasons or {"no_observations"})
    chosen = valid[0]
    peers = [feature for feature in valid[1:] if feature.sequence == chosen.sequence]
    if any(feature != chosen for feature in peers):
        return None, sorted(reasons | {"conflicting_sequence"})
    if as_of - chosen.captured > policy["max_age"]:
        reasons.add("stale")
    elif chosen.samples < policy["minimum_samples"]:
        reasons.add("under_sampled")
    else:
        return chosen, sorted(reasons)
    return None, sorted(reasons)
