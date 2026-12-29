"""Покрытие, интервалы и проверка знаков на общей сетке"""

from collections import Counter
from decimal import Decimal
from fractions import Fraction as Q
from math import ceil, floor

from attribution import (KEY, PAIRS, TERMS, VARIABLE, YEARS, analyze,
                         average, check, decimal, key, variable_id)
from geometry import joint_rows, sign, signs, symbol


def certified_factor(a, b):
    """Рациональное включение для логарифмического множителя, без логарифма от пропуска"""
    if a == b:
        k = 1/(1+a)
        return k, k
    t2 = ((a-b)/(2+a+b))**2
    n = 16
    scale = 10**42
    lower = 2/(2+a+b) * sum(t2**i/(2*i+1) for i in range(n))
    error = 2/(2+a+b) * t2**n / ((2*n+1)*(1-t2))
    return Q(floor(scale*lower), scale), Q(ceil(scale*(lower+error)), scale)


def identified(r, term):
    return r["forms"][term].point is not None


def direction(a, b):
    if a is None or b is None:
        return "UNKNOWN"
    if a*b < 0:
        return "OPPOSITE"
    if a*b > 0:
        return "SAME"
    return "BOTH_ZERO" if a == b else "ONE_ZERO"


COMPARISONS = {
    "exposure_flip": ("selection", "projected_diff"),
    "selection_vs_observed": ("selection", "observed_diff"),
    "projected_fee_flip": ("projected_diff", "net"),
    "archive_fee_flip": ("before_fee", "observed_diff"),
}


def point_fields(forms):
    points = {f: forms[f].point for f in TERMS}
    statuses = {f+"_status": "UNKNOWN" if points[f] is None else "CONDITIONAL" for f in TERMS}
    comparisons = {name: direction(points[a], points[b]) for name, (a, b) in COMPARISONS.items()}
    return points | statuses | comparisons


def log_base(batch, term):
    """Средняя точка при всех r = −1 и доказанный знак этой точки"""
    value, low, high = Decimal(0), Q(), Q()
    for r in batch:
        a = r["forms"][term].base
        value += r["factor"]*decimal(a)
        u, v = r["enclosure"]
        low += min(a*u, a*v)
        high += max(a*u, a*v)
    check(sign(low) == sign(high) == sign(value), f"log sign not certified {term}")
    return value/len(batch)


def bounds_row(ident, batch, forms):
    row = ident.copy()
    for term in TERMS:
        f = forms[term]
        lo, hi = f.ends()
        row[term+"_lower"], row[term+"_upper"] = lo, hi
        row[term+"_signs"] = "".join(symbol(x) for x in sorted(signs(f)))
        row[term+"_base"] = f.base
        # Неизвестные переменные разных периодов различны, множители строго положительны
        value = log_base(batch, term)
        row["log_"+term+"_lower"] = lo if isinstance(lo, str) else value
        row["log_"+term+"_upper"] = hi if isinstance(hi, str) else value
    return row


def log_points(batch):
    result = {}
    for term in TERMS:
        result["log_"+term] = (sum(r["factor"]*decimal(r["forms"][term].point)
                                   for r in batch)/len(batch)
                               if all(identified(r, term) for r in batch) else None)
    return result


def period_tables(dataset):
    records, points, bounds, logarithms, coeff, joint = [], [], [], [], [], []
    for period, (books, rows) in dataset.items():
        ident = dict(zip(KEY, period))
        holes = [r for r in rows if r["status"] != "CONDITIONAL"]
        triplet = {}
        for pair in PAIRS:
            record = analyze(books, rows, pair)
            record["enclosure"] = certified_factor(record["r1"], record["r2"])
            forms = record["forms"]
            check(all(f is not None for f in forms.values()), "undefined weight or outcome domain")
            triplet[pair] = forms
            records.append(record)
            pk = ident | dict(pair=pair)
            points.append(pk | point_fields(forms) | dict(
                unknown_issues=len(holes), exposure_gap=record["gap"],
                projected_cancellations=sum(variable_id(x) not in forms["projected_diff"].slopes for x in holes),
                reason="UNKNOWN_R80" if any(f.point is None for f in forms.values()) else ""))
            bounds.append(bounds_row(pk, [record], forms))
            low, high = record["enclosure"]
            logarithms.append(pk | dict(r1=record["r1"], r2=record["r2"], factor=record["factor"],
                                        factor_lower=low, factor_upper=high) | log_points([record]))
            for r in holes:
                v = variable_id(r)
                coeff.append(pk | dict(ordinal=r["ordinal"], security_id=r["security_id"],
                                       first_problem=r["first_problem"], status=r["status"], variable=v)
                             | {f: forms[f].slopes.get(v, Q()) for f in VARIABLE})
        joint.extend(joint_rows(ident, triplet))
    return records, points, bounds, logarithms, coeff, joint


def compare(samples):
    counts = {}
    for name in COMPARISONS:
        tally = Counter(x[name] for x in samples)
        counts[name] = dict(opposite=tally["OPPOSITE"], same=tally["SAME"], unknown=tally["UNKNOWN"],
                            one_zero=tally["ONE_ZERO"], both_zero=tally["BOTH_ZERO"],
                            comparable=len(samples)-tally["UNKNOWN"])
    return counts


def means_and_bounds(records, points):
    means, intervals, counts, joint = [], [], [], []
    for y in (*YEARS, "ALL"):
        span = [r for r in records if y == "ALL" or r["year"] == y]
        common = {key(r) for r in span}
        decomposed = common - {key(r) for r in span if not identified(r, "selection")
                               or not identified(r, "exposure")}
        projected = common - {key(r) for r in span if not identified(r, "projected_diff")}
        triplet = {}
        for p in PAIRS:
            pk = dict(year=y, pair=p)
            series = [r for r in span if r["pair"] == p]
            samples = [r for r in points if r["pair"] == p and (y == "ALL" or r["year"] == y)]
            counts.extend(pk | dict(comparison=f, **v) for f, v in compare(samples).items())
            for coverage, batch in (
                ("ALL", series),
                ("PAIR_G", [r for r in series if identified(r, "projected_diff")]),
                ("COMMON_G", [r for r in series if key(r) in projected]),
                ("COMMON_PARTS", [r for r in series if key(r) in decomposed]),
            ):
                check(batch, "empty group")
                forms = {t: average([r["forms"][t] for r in batch]) for t in TERMS}
                out = pk | dict(coverage=coverage, n=len(batch), lost=len(series)-len(batch))
                means.append(out | point_fields(forms) | log_points(batch))
                if coverage == "ALL":
                    triplet[p] = forms
                    intervals.append(bounds_row(pk | dict(n=len(batch)), batch, forms))
        joint.extend(joint_rows(dict(year=y), triplet))
    return means, intervals, counts, joint
