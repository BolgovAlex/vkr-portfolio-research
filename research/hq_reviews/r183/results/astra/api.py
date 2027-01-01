"""После закрытия - отбор по наличию хотя бы одной версии исхода R129 ALL"""

from fractions import Fraction

from r183 import feed


def _ratio(num, den):
    return Fraction(num, den) if den else None


def _decimal(value):
    return None if value is None else format(value, ".9f")


def _pct(value):
    return None if value is None else _decimal(100 * value)


def _counts(row):
    a = row["after"]
    n, x = row["signal"]["members"], a["exits"]
    m, e = a["missing"], a["missing_exit"]
    feed.require(0 <= e <= x <= n and 0 <= m - e <= n - x, "Баланс групп")
    return n, x, m, e


def _sum_counts(months):
    return tuple(map(sum, zip(*months))) if months else (0, 0, 0, 0)


def _gap(n, x, m, e):
    """Доля пропусков у выходов минус доля у оставшихся"""
    return _ratio(n * e - x * m, x * (n - x))


def _pooled(n, x, m, e) -> dict:
    before, after = _ratio(x, n), _ratio(x - e, n - m)
    change = after - before if after is not None and before is not None else None
    return {
        "members": n,
        "exits": x,
        "stays": n - x,
        "known": n - m,
        "missing": m,
        "known_exit": x - e,
        "missing_exit": e,
        "known_stay": n - x - (m - e),
        "missing_stay": m - e,
        "exit_missing_pct": _pct(_ratio(e, x)),
        "stay_missing_pct": _pct(_ratio(m - e, n - x)),
        "missing_rate_ratio": _decimal(_ratio(e * (n - x), x * (m - e))),
        "gap_pp": _pct(_gap(n, x, m, e)),
        "exit_share_pct": _pct(before),
        "observed_exit_share_pct": _pct(after),
        "composition_change_pp": _pct(change),
        "composition_bound_pp": _pct(abs(change)) if change is not None else None,
        "unrestricted_bound_pp": _pct(_ratio(m, n)) if n > m else None,
    }


def selection(rows) -> dict:
    """Сводка по строкам и парное сравнение с равными весами месяцев"""
    months = [_counts(r) for r in rows]
    paired = [c for c in months if 0 < c[1] < c[0]]
    exit_rates = [Fraction(e, x) for n, x, m, e in paired]
    stay_rates = [Fraction(m - e, n - x) for n, x, m, e in paired]
    gaps = [p - q for p, q in zip(exit_rates, stay_rates, strict=True)]
    k = len(paired)
    return {
        "months": len(months),
        **_pooled(*_sum_counts(months)),
        "comparable": k,
        "higher": sum(d > 0 for d in gaps),
        "same": sum(d == 0 for d in gaps),
        "lower": sum(d < 0 for d in gaps),
        "no_exits": sum(x == 0 for n, x, m, e in months),
        "no_stays": sum(n == x for n, x, m, e in months),
        "no_known": sum(n == m for n, x, m, e in months),
        "all_exits_missing": sum(x == e for n, x, m, e in paired),
        "mean_exit_missing_pct": _pct(_ratio(sum(exit_rates), k)),
        "mean_stay_missing_pct": _pct(_ratio(sum(stay_rates), k)),
        "mean_gap_pp": _pct(_ratio(sum(gaps), k)),
        "paired_rows": _pooled(*_sum_counts(paired)),
    }


def _sign(row):
    d = _gap(*_counts(row))
    if d is None:
        return "?"
    return "+" if d > 0 else "-" if d < 0 else "0"


def study() -> dict:
    rows = feed.cases()
    calendar = {}
    for r in rows:
        calendar.setdefault(r["after"]["end"][:4], []).append(r)

    years = {}
    for year, block in calendar.items():
        stats = selection(block)
        years[year] = {
            key: stats[key]
            for key in (
                "members", "exits", "missing", "missing_exit", "exit_missing_pct",
                "stay_missing_pct", "gap_pp", "composition_change_pp",
                "comparable", "mean_gap_pp",
            )
        }
        years[year]["signs"] = "".join(map(_sign, block))

    return {
        "version": feed.VERSION,
        "all": selection(rows),
        "ready": selection(r for r in rows if r["signal"]["ready"]),
        "not_ready": selection(r for r in rows if not r["signal"]["ready"]),
        "strict_out": selection(r for r in rows if r["after"]["strict_out"]),
        "dependent": selection(r for r in rows if not r["after"]["strict_out"]),
        "years": years,
    }
