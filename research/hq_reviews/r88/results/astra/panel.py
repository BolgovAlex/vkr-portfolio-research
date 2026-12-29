"""Две непересекающиеся выборки R88 и заранее заданная поправка"""

import csv
from collections import Counter
from fractions import Fraction as Q
from operator import itemgetter

KEY = ("year", "signal", "date", "security_id")
key = itemgetter(*KEY)
METHODS = ("MEAN5", "MED5", "PEERS", "PREV")


def indexed(path, subset=None):
    rows = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            k = key(row)
            if subset is not None and k not in subset:
                continue
            if k in rows:
                raise ValueError(f"{path.name} duplicate {k}")
            rows[k] = row
    if subset is not None and rows.keys() != subset:
        raise ValueError(f"{path.name} incomplete")
    return rows


def number(value):
    return Q(value) if value else None


def adjust(estimate, rate):
    """Цена в центах, ставка в USD на акцию, закрытие в расчет не входит"""
    if estimate is None:
        return None, "UNKNOWN", "NO_ESTIMATE"
    if estimate <= 0:
        return None, "STOP", "NONPOSITIVE_ESTIMATE"
    if rate is None:
        return None, "UNKNOWN", "NO_RATE"
    if rate < 0:
        return None, "STOP", "NEGATIVE_RATE"
    adjusted = estimate - 100 * rate
    if adjusted <= 0:
        return None, "STOP", "NONPOSITIVE_EX"
    return adjusted, "OK", ""


def errors(estimate, adjusted, target):
    """Положительный выигрыш означает снижение абсолютной ошибки"""
    if target is None or estimate is None or estimate <= 0:
        return None, None, None, None, "UNKNOWN"
    if target <= 0:
        raise ValueError("Invalid benchmark")
    deviation = estimate - target
    before = 10000 * abs(deviation) / target
    boundary = deviation / 50
    if adjusted is None:
        return before, None, None, boundary, "UNKNOWN"
    after = 10000 * abs(adjusted - target) / target
    delta = before - after
    result = "WIN" if delta > 0 else "LOSS" if delta < 0 else "TIE"
    return before, after, delta, boundary, result


def base_estimates(row, median, peers):
    if (median["method"], peers["method"]) != ("MED5", "PEERS"):
        raise ValueError("Method mismatch")
    total = number(row["sum5_cents"])
    return {
        "PREV": (number(row["prev_cents"]), "NO_PREV"),
        "MEAN5": (total / 5 if total is not None else None, "NO_FIVE_CLOSES"),
        "MED5": (number(median["estimate_cents"]), median["reason"]),
        "PEERS": (number(peers["estimate_cents"]), peers["reason"]),
    }


def known_panel(hq, events):
    rates = {k: Q(e["cash_usd"]) for k, e in events.items()
             if (e["status"], e["kind"], e["rows"]) == ("CONDITIONAL", "dividends", "1")}
    r86 = hq / "r86"
    base = indexed(r86 / "baseline/masked.csv")
    mask = {k for k, x in base.items() if x["event_rows"] == "1" and x["close_cents"]}
    if mask != rates.keys() or Counter(k[0] for k in mask) != {"2019": 125, "2021": 121}:
        raise ValueError("R82/R86 event mismatch")
    med = indexed(r86 / "results/sol_1/output/estimates.csv", mask)
    peers = indexed(r86 / "results/astra/output/estimates.csv", mask)
    rows = []
    for k in sorted(mask):
        if base[k]["original"] != "CONDITIONAL":
            raise ValueError(k)
        estimates = base_estimates(base[k], med[k], peers[k])
        rate = rates[k]
        for method in METHODS:
            estimate, missing = estimates[method]
            adjusted, status, reason = adjust(estimate, rate)
            truth = Q(base[k]["close_cents"])
            before, after, gain, bound, result = errors(estimate, adjusted, truth)
            rows.append(dict(zip(KEY, k), method=method, rate_usd=rate, truth_cents=truth,
                             estimate_cents=estimate, adjusted_cents=adjusted,
                             absolute_bp=before, adjusted_absolute_bp=after, status=status,
                             reason=missing if estimate is None else reason,
                             adjusted_method=method + "_EX", gain_bp=gain,
                             boundary_usd=bound, result=result))
    return rows


def transfer_row(k, method, estimate, ref, rate, candidate, event_status):
    adjusted, status, reason = adjust(estimate, rate)
    cta = number(ref["cta_cents"])
    before, after, gain, bound, result = errors(estimate, adjusted, cta)
    return dict(zip(KEY, k), method=method, model_rate_usd=rate, estimate_cents=estimate,
                adjusted_cents=adjusted, status=status, reason=reason,
                adjusted_method=method + "_EX", symbol=ref["symbol"], basis=ref["basis"],
                identity=ref["identity"], r82_status=event_status,
                price_status_r86=ref["price_status_r86"], candidate_cents=candidate,
                cta_cents=cta, cta_absolute_bp=before, cta_adjusted_absolute_bp=after,
                cta_gain_bp=gain, cta_boundary_usd=bound, cta_result=result,
                cta_reason="NO_CTA_PAIR" if cta is None else reason)


def nee_comparison(row, secondary):
    """Сценарий R87 отдельно от основного результата и отдельно от CTA"""
    estimate = row["estimate_cents"]
    candidate = row["candidate_cents"]
    alt, _, _ = adjust(estimate, secondary)
    original, nominal, gain, boundary, result = errors(estimate, row["adjusted_cents"], candidate)
    _, other, _, _, _ = errors(estimate, alt, candidate)
    if nominal is None or other is None:
        raise ValueError("NEE comparison incomplete")
    return {f: row[f] for f in (*KEY, "method", "symbol", "candidate_cents", "cta_cents",
                                "estimate_cents", "model_rate_usd", "adjusted_cents")} | dict(
        secondary_usd=secondary, secondary_estimate_cents=alt,
        candidate_absolute_bp=original, candidate_model_bp=nominal,
        candidate_secondary_bp=other, gain_vs_original_bp=gain, gain_vs_secondary_bp=other - nominal,
        candidate_boundary_usd=boundary, candidate_result=result,
        cta_reason=row["cta_reason"], official_close="UNKNOWN")


def transfer_panel(hq, events, known_keys):
    refs = indexed(hq / "r88/shared/reference.csv")
    priority = indexed(hq / "r86/acceptance/output/priority.csv")
    joint = indexed(hq / "r87/acceptance/output/joint.csv")
    if (refs.keys() != priority.keys() or refs.keys() != joint.keys()
            or Counter(k[0] for k in refs) != {"2019": 10, "2021": 10}
            or not known_keys.isdisjoint(refs)):
        raise ValueError("Priority keys")
    rows, nee = [], []
    for k in sorted(refs):
        ref, baseline, prior = refs[k], priority[k], joint[k]
        if (ref["cta_cents"] != prior["cta_cents"] or ref["symbol"] != prior["symbol"]
                or baseline["candidate_cents"] != prior["candidate_cents"]):
            raise ValueError(k)
        rate = number(ref["model_rate_usd"])
        for method in METHODS:
            estimate = number(baseline[method.lower() + "_cents"])
            row = transfer_row(k, method, estimate, ref, rate,
                               Q(baseline["candidate_cents"]), events[k]["status"])
            rows.append(row)
            if ref["symbol"] == "NEE":
                nee.append(nee_comparison(row, Q(prior["secondary_usd"])))
    return rows, nee
