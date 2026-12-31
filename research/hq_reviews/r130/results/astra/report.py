"""Сводки по неповторяющимся парам, окнам и правым краям"""

from fractions import Fraction as Q

from r130 import feed
from r130.results.astra import metrics


def totals(rows, fields):
    return {f: sum(r[f] for r in rows) for f in fields}


def distinct(rows):
    out: dict = dict(pairs=len(rows), **totals(rows, ("members", "no_key", "no_fields", "qualified")))
    for sample in feed.SAMPLES:
        out[sample] = {
            "raw": sum(r[sample + "_raw"] for r in rows),
            "raw_no_key": sum(r[sample + "_raw_no_key"] for r in rows),
            "raw_no_fields": sum(r[sample + "_raw_no_fields"] for r in rows),
            "missing": sum(r[sample + "_missing"] for r in rows),
            "usable": sum(r[sample] for r in rows),
            "good": sum(r[sample] >= 60 for r in rows),
            "empty": sum(r[sample] == 0 for r in rows),
            "thin": sum(0 < r[sample] < 60 for r in rows),
        }
    return out


def concentration(rows):
    active = [r for r in rows if r["good"]]
    if not active:
        return {"windows": 0, "mean_ess": "UNKNOWN"}
    weakest = min(active, key=lambda x: x["retained"])
    maximum = max(active, key=lambda x: x["square_share"])
    return {
        "windows": len(active),
        "mean_ess": metrics.rounded(sum(r["ess"] for r in active) / len(active)),
        "mean_uniform_ess": metrics.rounded(Q(sum(r["rows"] for r in active), len(active))),
        "mean_retained": metrics.rounded(sum(r["retained"] for r in active) / len(active)),
        "lowest_retained": metrics.display(weakest),
        "largest_square_share": metrics.display(maximum),
    }


def period(name, sample, windows, mass):
    selected = [r for r in windows if r["sample"] == sample]
    kept = [mass[r["end"], sample] for r in selected]
    return dict(period=name, sample=sample, signals=len(selected), **totals(selected, (
        "members", "no_key", "no_fields", "no_answer", "usable", "empty", "thin", "good",
        "ready", "strict")), rows_in_good=sum(r["rows"] for r in kept),
        failed_keys_36=sum(r["key_months"] < 36 for r in selected),
        failed_fields_36=sum(r["field_months"] < 36 <= r["key_months"] for r in selected),
        failed_answer_36=sum(r["good"] < 36 <= r["field_months"] for r in selected),
        failed_keys_60=sum(r["key_months"] < 60 for r in selected),
        failed_fields_60=sum(r["field_months"] < 60 <= r["key_months"] for r in selected),
        failed_answer_60=sum(r["good"] < 60 <= r["field_months"] for r in selected))


def report(tables):
    past, current = tables["past"], tables["current"]
    windows = tables["windows"]
    mass = {(r["end"], r["sample"]): r for r in tables["concentration"]}
    by_key = {(r["end"], r["sample"]): r for r in windows}
    early = [p for p in past if p["early_source"] == "s03"]
    periods = []
    for label, last in (("FIRST", feed.CALENDAR[1]), ("1997-2001", feed.CALENDAR[60]),
                        ("1997-2021", feed.END)):
        subset = [r for r in windows if r["end"] <= last]
        periods.extend(period(label, s, subset, mass) for s in feed.SAMPLES)
    tables["periods"] = periods
    s = {
        "scope": "US_INDEX_DEVELOPMENT", "calendar_signals": len(feed.DAYS),
        "status": "PARTIAL" if tables["stops"] else "OK",
        "calculated": len(current), "stops": tables["stops"],
        "history": distinct(past), "early_pairs": distinct(early),
        "current": totals(current, sorted(current[0].keys() - {"end", "signal"})) if current else {},
        "days_with_gain": sum(r["b_only"] > 0 for r in current),
        "eight_gained": [r["signal"] for r in current if r["full"] < 8 <= r["b"]],
        "v16_complete": sum(r["outside_b"] == 0 and r["v16"] > 0 for r in current),
        "periods": periods, "coverage": tables["coverage"], "concentration": {},
        "historical_availability": "UNKNOWN", "model_quality": "UNKNOWN",
        "training": 0, "market_admission": "STOP", "market_years_traversed": 0,
    }
    for sample in feed.SAMPLES:
        s["concentration"][sample] = {
            label: concentration([r for r in mass.values() if r["sample"] == sample
                                  and r["good"] >= threshold])
            for label, threshold in (("observed", 1), ("ready", 36), ("strict", 60))}
    s["differences"] = {}
    for a, b in (("BASE", "EARLY"), ("EARLY", "ANY")):
        pairs = [(by_key[d["end"], a], by_key[d["end"], b]) for d in current]
        s["differences"][a + "_to_" + b] = dict(
            changed=sum(x["usable"] != y["usable"] for x, y in pairs),
            last_change=max((x["signal"] for x, y in pairs if x["usable"] != y["usable"]),
                            default="NONE"),
            rows=sum(y["usable"] - x["usable"] for x, y in pairs),
            changed_good=sum(x["good"] != y["good"] for x, y in pairs),
            added_36=sum(x["good"] < 36 <= y["good"] for x, y in pairs),
            lost_36=sum(y["good"] < 36 <= x["good"] for x, y in pairs),
            changed_60=sum(x["strict"] != y["strict"] for x, y in pairs))
    if tables["stops"]:
        return s, (f"## Неполная проверка B\n\nПолучено {len(current)} из {len(feed.DAYS)} дат. "
                   "Остальные UNKNOWN, причины в stops.csv. Рыночный допуск STOP\n")
    from r130.results.astra.chapter import section
    return s, section(s, tables)
