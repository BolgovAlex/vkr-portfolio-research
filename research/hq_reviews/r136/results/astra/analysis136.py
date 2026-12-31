"""Сводки по прогнозам до получения фактических изменений"""

from math import fsum, log1p
from r136 import feed
from .api import certificate

EPS = 1e-10
BP = 10000
PAIRS = ("history", "half")
COLUMNS = ("bound", "regret", "slack")


def sign(x):
    return "positive" if x > 0 else "negative" if x < 0 else "zero"


def curvature(s, matrix, share):
    """Проверка через концы, без использования предоставленных промежуточных весов"""
    y, z = s["y"], s["z"]
    fee = s["t"] * feed.turnover(s["c"], s["e"], y)
    extra = 2 * s["t"] * min(s["P"], s["N"])
    delta = [v - u for u, v in zip(y, z, strict=True)]

    def premium(r):
        old = fsum((1., -fee, *(w*a for w,a in zip(y,r,strict=True))))
        q = fsum((-extra, *(d*a for d,a in zip(delta,r,strict=True)))) / old
        return log1p(share*q) - share*log1p(q)

    return fsum(map(premium, matrix)) / len(matrix)


def measure(s):
    """В журнал месяца попадают только показатели для группировки"""
    values = certificate(s)
    h, b = s["dh"], s["db"]
    p, n = max(0., h, b), max(0., -h, -b)
    spread = p+n
    opposed = p > 0 and n > 0
    share = s["lambdas"]["robust"]
    predicted = p*n/spread if spread else 0.
    # При разных знаках линейные потери H и B в робастной точке совпадают
    correction = min(curvature(s, s[k], share) for k in ("H","B")) if opposed else 0.
    if (abs(predicted - values["robust"]["bound"]) > feed.TOL or
            abs(predicted - correction - values["robust"]["regret"]) > feed.TOL or
            correction < -feed.TOL):
        raise ValueError("CURVATURE")
    # Прямое сравнение записанного пакета и эквивалентной формы через концы
    raw = 0.
    if s["ready"]:
        probe = dict(s, z=s["weights"]["robust"])
        raw = max(max(0., d)-feed.gap(probe, s[k]) for k,d in (("H",h),("B",b)))
        if abs(raw-values["robust"]["regret"]) > feed.TOL:
            raise ValueError("DIRECT")
    for v in values.values():
        v["slack"] = v["bound"] - v["regret"]

    distance = max((abs(a-b) for a,b in zip(s["y"],s["z"],strict=True)), default=0.)
    overlap = {}
    for other in PAIRS:
        diff = max((abs(a-b) for a,b in zip(s["weights"]["robust"],
                                            s["weights"][other],strict=True)), default=0.)
        overlap[other] = dict(same_weights=diff == 0., small_change=0 < diff <= feed.TOL,
                              same_lambda=share == s["lambdas"][other])
    return dict(strict=s["end"] <= feed.STRICT_END, ready=bool(s["ready"]),
                distinct=distance > 0, near_ends=0 < distance <= feed.TOL,
                h=sign(h), b=sign(b), opposed=opposed,
                near_h=0 < abs(h) <= EPS, near_b=0 < abs(b) <= EPS,
                small_sum=0 < spread <= EPS, sensitive=0 < spread <= 100*EPS,
                near_conflict=opposed and min(p,n) <= EPS,
                interior=0 < share < 1, raw_negative=raw < 0,
                sign_changed=sign(raw) != sign(values["robust"]["regret"]),
                overlap=overlap, values=values)


def counts(period, rows):
    active = [r for r in rows if r["ready"]]
    apart = [r for r in active if r["distinct"]]
    signs = ("negative","zero","positive")
    split = {f"H_{h}_B_{b}":sum(r["h"] == h and r["b"] == b for r in apart)
             for h in signs for b in signs}
    diagnostics = {k:sum(int(r[k]) for r in apart)
                   for k in ("near_ends", "opposed", "near_h", "near_b", "small_sum",
                             "sensitive", "near_conflict", "raw_negative", "sign_changed")}
    return dict(period=period, signals=len(rows), cash=len(rows)-len(active), ready=len(active),
                coincident=len(active)-len(apart), distinct=len(apart),
                interior=sum(r["interior"] for r in apart), **diagnostics, **split)


def small(values):
    return 0 < sum(v != 0 for v in values) < 5 or 0 < sum(abs(v) > EPS for v in values) < 5


def may_publish(values, exposed):
    if not any(abs(v) > EPS for v in values) or small(values):
        return False
    return not any(small([a-b for a,b in zip(values, earlier, strict=True)]) for earlier in exposed)


def forecast_table(period, rows):
    # Одна численная база на всем строгом календаре, без сумм на подмножествах
    exposed, published = [], {}
    for name in ("robust","history","half","floor","full"):
        vals = [r["values"][name] for r in rows]
        published[name] = {}
        for key in COLUMNS:
            v = [val[key] for val in vals]
            total = fsum(v)
            line: dict = dict(period=period, rule=name, metric=key, n=len(v),
                        negative=sum(x<0 for x in v), zero=v.count(0.),
                        positive=sum(x>0 for x in v), below_minus_eps=sum(x < -EPS for x in v),
                        near_zero=sum(0 < abs(x) <= EPS for x in v))
            ok = period == "STRICT" and may_publish(v, exposed)
            if ok:
                exposed.append(v)
            if ok or (period=="LATE" and not small(v) and any(abs(x)>EPS for x in v)):
                line["sign"] = sign(total)
            else:
                line["sign"] = None
            line["mean_bp"] = round(BP * total / len(v), 4) if ok else None
            published[name][key] = line
    return [published[name][key] for name in feed.RULES for key in COLUMNS]


def comparisons(period, rows, forecasts):
    scores = {(r["rule"],r["metric"]):r["mean_bp"] for r in forecasts}
    apart = [r for r in rows if r["distinct"]]
    for other in PAIRS:
        matches = [r["overlap"][other] for r in apart]
        for metric in ("bound","regret"):
            vector = [r["values"]["robust"][metric]-r["values"][other][metric] for r in rows]
            if metric=="bound" and any(v>feed.TOL for v in vector):
                raise ValueError("BOUND")
            a, b = scores["robust",metric], scores[other,metric]
            ok = a is not None and b is not None and not small(vector)
            yield dict(period=period, control=other, metric=metric, n=len(rows),
                       same_all=sum(r["overlap"][other]["same_weights"] for r in rows),
                       distinct_ends=len(apart),
                       same_weights=sum(m["same_weights"] for m in matches),
                       same_lambda=sum(m["same_lambda"] for m in matches),
                       small_change=sum(m["small_change"] for m in matches),
                       lower=sum(x<0 for x in vector), higher=sum(x>0 for x in vector),
                       equal=vector.count(0.), near_equal=sum(0<abs(x)<=EPS for x in vector),
                       sign=sign(fsum(vector)) if not small(vector) and any(abs(x)>EPS for x in vector) else None,
                       diff_bp=round(a-b,4) if ok else None)


def aggregate(rows):
    results = dict(signs=[], forecasts=[], comparisons=[])
    for period, strict in (("STRICT", True), ("LATE", False)):
        window = [r for r in rows if r["strict"] == strict]
        if not window:
            raise ValueError("NO_WINDOW")
        results["signs"].append(counts(period,window))
        table = forecast_table(period,window)
        results["forecasts"].extend(table)
        results["comparisons"].extend(comparisons(period,window,table))
    return results


def scope(rows):
    return dict(signals=len(rows), ready=sum(r["ready"] for r in rows),
                strict_signals=sum(r["strict"] for r in rows),
                strict_ready=sum(r["strict"] and r["ready"] for r in rows))
