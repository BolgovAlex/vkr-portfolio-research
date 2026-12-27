"""Сверка выдачи каждой фазы по неизменным проекциям"""

import json
from collections import Counter, defaultdict
from hashlib import sha256

from adapter import KEY_FIELDS, REGIMES, positive_scale, process


def row_digest(value):
    canonical = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(canonical.encode("ascii")).hexdigest()


def index_scales(rows):
    scales = {}
    for row in rows:
        key = (row["regime"], row["date"])
        if key in scales or key[0] not in REGIMES[1:]:
            raise ValueError(f"Недопустимый или повторный ключ шкалы {key}")
        scales[key] = str(positive_scale(row["scale"]))
    return scales


def request_for(row, regime, scale):
    return {"op": "pick", **{name: row[name] for name in KEY_FIELDS},
            "regime": regime, "scale": scale, "row": dict(row)}


def checked_pick(request, original, scale):
    """Связывает запрос с собственной заранее проверенной строкой и шкалой"""
    if request["row"] != original:
        return {"status": "STOP", "reason": "PINNED_PROJECTION_CONFLICT"}
    if request["scale"] != scale:
        return {"status": "STOP", "reason": "PINNED_SCALE_CONFLICT"}
    return process(request)


def audit_delivery(price_rows, scale_rows):
    """Проверяет режим исходной цены и три производные цены на каждой строке"""
    before = row_digest(price_rows)
    scale_before = row_digest(scale_rows)
    scales = index_scales(scale_rows)
    counts = defaultdict(Counter)
    seen = set()
    for row in price_rows:
        key = tuple(row[name] for name in KEY_FIELDS)
        if key in seen:
            raise ValueError(f"Повтор ценовой проекции {key}")
        seen.add(key)
        for regime in REGIMES:
            scale = "1" if regime == "source" else scales[regime, row["date"]]
            answer = checked_pick(request_for(row, regime, scale), row, scale)
            expected = "STOP" if row["phase"] == "conditional_close" else row["status"]
            if answer["status"] != expected:
                raise ValueError(f"Ценовая проекция расходится с выдачей {key}/{regime} {answer}")
            if expected == "OK":
                name = "source_cents" if regime == "source" else f"m{regime}_cents"
                if answer.get("cents") != int(row[name]):
                    raise ValueError(f"Выдана другая цена {key}/{regime}")
            elif "cents" in answer or not answer.get("reason"):
                raise ValueError(f"Цена передана при остановке {key}/{regime}")
            counts[row["phase"], regime][answer["status"]] += 1
    if row_digest(price_rows) != before or row_digest(scale_rows) != scale_before:
        raise ArithmeticError("Исходные проекции или шкалы изменены")

    rows = [
        {"phase": phase, "regime": regime, "ok": states["OK"], "unknown": states["UNKNOWN"],
         "stop": states["STOP"], "calls": sum(states.values())}
        for (phase, regime), states in sorted(counts.items())
    ]
    return {
        "summary": {
            "projected_rows": len(price_rows),
            "calls": sum(row["calls"] for row in rows),
            "ok_calls": sum(row["ok"] for row in rows),
            "unknown_calls": sum(row["unknown"] for row in rows),
            "stop_calls": sum(row["stop"] for row in rows),
            "price_projection_sha256": before,
            "scale_projection_sha256": scale_before,
            "original_rows_unchanged": True,
        },
        "rows": {"delivery.csv": rows},
    }


def synthetic_projection():
    return {
        "phase": "execution", "signal": "2030-01-03", "date": "2030-01-04", "security_id": "SYN.001",
        "status": "OK", "source_cents": "200", "m0_cents": "240", "m1_cents": "200", "m2_cents": "180",
    }


def synthetic_examples():
    row = synthetic_projection()
    example = request_for(row, "0", "6/5")
    another = request_for({**row, "security_id": "SYN.002"}, "0", "6/5")
    cases = []

    for label, probe, expected in (
        ("SOURCE_REPLACED_BY_DERIVED",
         {**example, "row": {**row, "source_cents": row["m0_cents"]}}, "STOP"),
        ("DERIVED_SCALED_TWICE", {**example, "row": {**row, "m0_cents": "288"}}, "STOP"),
        ("WRONG_DATE", {**example, "date": "2030-01-05"}, "STOP"),
        ("CONDITIONAL_PHASE", {**example, "phase": "conditional_close"}, "STOP"),
        ("UNKNOWN_WITH_NONEMPTY_FIELDS", {**example, "row": {**row, "status": "UNKNOWN"}}, "STOP"),
        ("UNKNOWN_WITHOUT_PRICE", {**example, "row": {**row, "status": "UNKNOWN",
          "source_cents": "", "m0_cents": "", "m1_cents": "", "m2_cents": ""}}, "UNKNOWN"),
    ):
        result = process(probe)
        if result["status"] != expected or "cents" in result:
            raise ArithmeticError(f"Подмена прошла в вымышленном запросе {label}")
        cases.append({
            "scope": "SYNTHETIC_ONLY", "case": label, "status": result["status"], "reason": result["reason"],
            "unrelated_valid_projection": process(another)["status"],
        })

    original_source = request_for(row, "source", "1")
    original_source["row"]["source_cents"] = row["m0_cents"]
    guarded = checked_pick(original_source, row, "1")
    if guarded != {"status": "STOP", "reason": "PINNED_PROJECTION_CONFLICT"}:
        raise ArithmeticError("Подмена исходной цены прошла границу проверенного среза")
    cases.append({
        "scope": "SYNTHETIC_ONLY", "case": "SOURCE_MODE_PINNED_PROJECTION_SUBSTITUTION",
        "status": guarded["status"], "reason": guarded["reason"],
        "unrelated_valid_projection": process(another)["status"],
    })
    return {"request": example, "response": process(example)}, cases
