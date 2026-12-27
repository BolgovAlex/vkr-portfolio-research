"""Потери и резкие границы для общего исхода двух прогнозов"""
from fractions import Fraction as Q

from panel import LEVELS, MODELS, require

T = tuple(Q(t + "/100") for t in LEVELS)
BP = 10000


def loss(y, q, t):
    return (y - q) * (t - int(y < q))


def mean_loss(y, forecasts):
    return sum(loss(y, q, t) for q, t in zip(forecasts, T, strict=True)) / 3


def envelope(history, boosted):
    """Проверяем каждый узел с источником, даже если его значение повторилось"""
    knots = [(m + "_q" + t, q) for m, values in zip(MODELS, (history, boosted), strict=True)
             for t, q in zip(LEVELS, values, strict=True)]
    edge = Q(-1)
    right = max(edge, *(q for _, q in knots)) + 1
    nodes = [("domain_left", edge), *knots, ("right_tail", right)]
    leftmost = min(q for _, q in knots)
    checks = []
    for name, y in nodes:
        feasible = y >= edge
        h = mean_loss(y, history) if feasible else None
        b = mean_loss(y, boosted) if feasible else None
        checks.append(dict(node=name, y_test=y, feasible=int(feasible),
                           left_tail=int(feasible and y <= leftmost),
                           right_tail=int(name == "right_tail"), history=h, boosted=b,
                           delta=None if b is None or h is None else b - h))
    values = [r["delta"] for r in checks if r["feasible"]]
    lo, hi = min(values), max(values)
    for r in checks:
        r.update(at_min=int(r["delta"] == lo), at_max=int(r["delta"] == hi))
    return lo, hi, checks


def evaluate(panel):
    keys, levels, nodes = [], [], []
    for row in panel:
        key = {k: row[k] for k in ("signal", "month", "security_id", "status")}
        y = row["y"]
        h, b = [tuple(Q(row[m + "_q" + t]) for t in LEVELS) for m in MODELS]
        for tag, t, qh, qb in zip(LEVELS, T, h, b, strict=True):
            lh = loss(y, qh, t) if y is not None else None
            lb = loss(y, qb, t) if y is not None else None
            levels.append(dict(**key, level=tag, y=y, q_history=qh, q_boosted=qb,
                               history=lh, boosted=lb,
                               delta=lb - lh if lb is not None and lh is not None else None,
                               below_history=int(y < qh) if y is not None else None,
                               below_boosted=int(y < qb) if y is not None else None))
        lh = lb = d = lo = hi = None
        if y is not None:
            lh, lb = mean_loss(y, h), mean_loss(y, b)
            d = lo = hi = lb - lh
        elif row["exit"]:
            lo, hi, checks = envelope(h, b)
            nodes.extend({**key, **c} for c in checks)
        keys.append(dict(**key, history=lh, boosted=lb, delta=d, lower=lo, upper=hi))
    return keys, levels, nodes


def sign(lo, hi):
    if lo is None or hi is None:
        return "UNKNOWN"
    if hi < 0:
        return "BOOSTED_LOWER"
    if lo > 0:
        return "HISTORY_LOWER"
    return "TIE" if lo == hi else "INCLUDES_ZERO"


def paired(rows):
    observed = [r for r in rows if r["delta"] is not None]
    n = len(observed)
    result: dict = {"paired": n}
    for model in ("history", "boosted", "delta"):
        total = sum((r[model] for r in observed), Q())
        result[model + "_bp"] = BP * total / n if n else None
    return result


def summarize(rows, n_all) -> dict:
    dated = [r for r in rows if r["lower"] is not None]
    n = len(dated)
    measures = paired(dated)
    known = sum((r["delta"] for r in dated if r["delta"] is not None), Q())
    lower, upper = [BP * sum((r[c] for r in dated), Q()) / n if n else None
                    for c in ("lower", "upper")]
    return dict(total=len(rows), no_exit=len(rows) - n, calendar=n, unknown=n - measures["paired"],
                **measures, contribution_bp=BP * known / n_all if measures["paired"] else None,
                lower_bp=lower, upper_bp=upper, sign=sign(lower, upper))


def groups(rows):
    yield "all", "all", rows
    for field in ("month", "security_id"):
        for name in sorted({r[field] for r in rows}):
            yield field, name, [r for r in rows if r[field] == name]


def aggregate(keys, levels):
    n_all = sum(r["delta"] is not None for r in keys)
    require(n_all > 0, "panel", "NO_PAIRS")
    comparison, excluded, quantiles = [], [], []
    overall = summarize(keys, n_all)
    for field, name, subset in groups(keys):
        within = summarize(subset, n_all)
        comparison.append(dict(group=field, name=name, **within))
        if field == "all" or not within["calendar"]:
            continue
        kept = [r for r in keys if r[field] != name and r["lower"] is not None]
        after = summarize(kept, n_all)
        shifts = {"change_" + k: after[k] - overall[k] for k in ("delta_bp", "lower_bp", "upper_bp")}
        excluded.append(dict(group=field, removed=name, removed_calendar=within["calendar"],
                             removed_paired=within["paired"], **{k: after[k] for k in (
                                 "calendar", "paired", "unknown", "history_bp", "boosted_bp",
                                 "delta_bp", "lower_bp", "upper_bp", "sign")}, **shifts))
    for field, name, records in groups(levels):
        for level in LEVELS:
            rows = [r for r in records if r["level"] == level and r["delta"] is not None]
            counts = {}
            for m in ("history", "boosted"):
                hits = sum(r["below_" + m] for r in rows)
                counts["below_" + m] = hits
                counts["share_" + m] = Q(hits, len(rows)) if rows else None
            quantiles.append(dict(group=field, name=name, level=level, **paired(rows), **counts))
    return comparison, excluded, quantiles
