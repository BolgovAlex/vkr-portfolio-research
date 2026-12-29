"""Ошибки на общих масках, вклад дат и одинаковый вес каждой сессии."""

from collections import Counter, defaultdict
from math import lcm
from fractions import Fraction as Q
from typing import NamedTuple

from panel import YEARS, Mask, require

METHODS = ("PEERS", "PREV", "MEAN5")
SAMPLES = ("ALL", "EVENT", "NO_EVENT", "EVENT_SESSION", "OTHER_SESSION")
SCOPES = {
    "PEERS_PREV": ("PEERS", "PREV"),
    "PEERS_MEAN5": ("PEERS", "MEAN5"),
    "ALL_THREE": METHODS,
}


def total(values):
    """Попарная сумма дробей ограничивает рост промежуточных знаменателей."""
    terms = list(values)
    while len(terms) > 1:
        terms = [a + b for a, b in zip(terms[::2], terms[1::2])] + (terms[-1:] if len(terms) % 2 else [])
    return terms[0] if terms else Q(0)


def ratio(num, den):
    return Q(num) / den if den else None


def metric(errors, dates):
    n = len(errors)
    counts = Counter(dates)
    # Целые массы с общим кратным для точных квантилей с равным весом дат
    unit = lcm(*counts.values())
    weights = [unit // counts[d] for d in dates]
    mass = unit * len(counts)
    ordered = sorted((abs(e), w) for e, w in zip(errors, weights, strict=True))
    above = sum(e > 100 for e, w in ordered)
    cumulative = 0
    q50 = q95 = None
    for value, weight in ordered:
        cumulative += weight
        if q50 is None and 2*cumulative >= mass:
            q50 = value
        if 20*cumulative >= 19*mass:
            q95 = value
            break
    return dict(status="OK" if n else "UNKNOWN", mae_bp=ratio(total(v for v, w in ordered), n),
                p50_bp=ordered[(n-1)//2][0] if n else None,
                p95_bp=ordered[(95*n-1)//100][0] if n else None,
                max_bp=ordered[-1][0] if n else None, above100=above if n else None,
                above100_share=ratio(above, n), mean_signed_bp=ratio(total(errors), n),
                dates=len(counts), date_mae_bp=ratio(total(v*w for v, w in ordered), mass),
                date_p50_bp=q50, date_p95_bp=q95,
                date_above100_share=ratio(sum(w for v, w in ordered if v > 100), mass),
                date_signed_bp=ratio(total(e*w for e, w in zip(errors, weights)), mass))


class Day(NamedTuple):
    key: tuple
    size: int
    base_sum: Q
    peer_sum: Q
    mass: Q
    wins: int
    ties: int

    @property
    def gain(self):
        return self.base_sum - self.peer_sum


def day_scores(masks: list[Mask], other):
    grouped = defaultdict(list)
    for mask in masks:
        grouped[mask.key[:3]].append((abs(mask.errors[other]), abs(mask.errors["PEERS"])))
    return [
        Day(k, len(items), total(b for b, p in items), total(p for b, p in items),
            total(abs(b-p) for b, p in items),
            sum(p < b for b, p in items), sum(p == b for b, p in items))
        for k, items in sorted(grouped.items())
    ]


def comparison(days) -> tuple[dict, list[Day]]:
    """Выгода положительна при меньшей абсолютной ошибке PEERS."""
    n = sum(d.size for d in days)
    t = len(days)
    wins = sum(d.wins for d in days)
    ties = sum(d.ties for d in days)
    dw = sum(d.gain > 0 for d in days)
    dt = sum(d.gain == 0 for d in days)
    gain = total(d.gain for d in days)
    # Отбор не использует знак общей разности за день
    ranked = sorted(days, key=lambda d: (-d.mass, d.key))
    selected = ranked[:10]
    part = total(d.gain for d in selected)
    part_size = sum(d.size for d in selected)
    return dict(
        status="OK" if n else "UNKNOWN", dates=t,
        wins=wins, ties=ties, losses=n-wins-ties,
        win_share=ratio(wins, n), tie_share=ratio(ties, n), loss_share=ratio(n-wins-ties, n),
        base_mae_bp=ratio(total(d.base_sum for d in days), n),
        peers_mae_bp=ratio(total(d.peer_sum for d in days), n), gain_bp=ratio(gain, n),
        date_base_mae_bp=ratio(total(d.base_sum/d.size for d in days), t),
        date_peers_mae_bp=ratio(total(d.peer_sum/d.size for d in days), t),
        date_gain_bp=ratio(total(d.gain/d.size for d in days), t),
        date_win_share=ratio(total(Q(d.wins, d.size) for d in days), t),
        date_tie_share=ratio(total(Q(d.ties, d.size) for d in days), t),
        date_loss_share=ratio(total(Q(d.size-d.wins-d.ties, d.size) for d in days), t),
        dates_won=dw, dates_tied=dt, dates_lost=t-dw-dt,
        top_dates=len(selected), top_keys=part_size, top_gain_bp=ratio(part, n),
        top_net_share=ratio(part, gain), top_mass_share=ratio(total(d.mass for d in selected),
                                                              total(d.mass for d in days)),
        rest_gain_bp=ratio(gain-part, n), without_top_gain_bp=ratio(gain-part, n-part_size),
    ), ranked


def sample_groups(masks, event_days):
    for year in (*YEARS, "BOTH"):
        rows = [r for r in masks if year == "BOTH" or r.key[0] == year]
        for sample in SAMPLES:
            if sample == "ALL":
                chosen = rows
            elif sample in ("EVENT", "NO_EVENT"):
                chosen = [r for r in rows if r.event == (sample == "EVENT")]
            else:
                chosen = [r for r in rows if (r.key[:3] in event_days) == (sample == "EVENT_SESSION")]
            yield year, sample, chosen


def statistics(masks, event_days):
    errors, comparisons, dates = [], [], []
    for year, sample, rows in sample_groups(masks, event_days):
        available = {m: [r for r in rows if m in r.errors] for m in METHODS}
        info = dict(year=year, sample=sample, known=len(rows))
        cache = {}

        def add(method, scope, group):
            key = (method, tuple(r.key for r in group))
            if key not in cache:
                cache[key] = metric([r.errors[method] for r in group], [r.key[:3] for r in group])
            errors.append(dict(info, method=method, scope=scope, available=len(available[method]),
                               common=len(group), coverage=ratio(len(group), len(rows)), **cache[key]))

        for method in METHODS:
            add(method, "OWN", available[method])
        for scope, methods in SCOPES.items():
            group = [r for r in rows if all(m in r.errors for m in methods)]
            for method in methods:
                add(method, scope, group)
            for other in methods[1:]:
                # Строгое сопоставление базы и PEERS, включая общую сетку трех методов
                key = (other, tuple(r.key for r in group))
                ck = ("pair", key)
                if ck not in cache:
                    cache[ck] = comparison(day_scores(group, other))
                summary, ranked = cache[ck]
                comparisons.append(dict(info, common=len(group), scope=scope, baseline=other,
                                        **summary))
                for rank, d in enumerate(ranked, 1):
                    y, signal, date = d.key
                    dates.append(dict(year=y, signal=signal, date=date, security_id="",
                                      period=year, sample=sample, scope=scope, baseline=other,
                                      n=d.size, base_mae_bp=d.base_sum/d.size,
                                      peers_mae_bp=d.peer_sum/d.size, gain_bp=d.gain/d.size,
                                      sum_abs_change_bp=d.mass, sum_gain_bp=d.gain,
                                      contribution_bp=d.gain/len(group), rank=rank, top10=int(rank <= 10)))
    dates.sort(key=lambda r: (r["year"], r["signal"], r["date"], r["period"], r["sample"],
                              r["scope"], r["baseline"]))
    return errors, comparisons, dates


def baseline_check(errors, reference, fmt):
    """Проверка ключей и единиц на опубликованном пересечении PREV и MEAN5."""
    reference_key = lambda r: (r["year"], r["sample"], r["method"])
    actual = {reference_key(r): r for r in errors if r["scope"] == "ALL_THREE"}
    require(len(reference) == len({reference_key(r) for r in reference}) == 18, "errors", "REFERENCE_KEYS")
    for row in reference:
        key = reference_key(row)
        a = actual[key]
        require(a["common"] == int(row["common"]), key, "COMMON")
        # На входах R86 общий набор трех методов совпал с общим набором двух ориентиров
        require(all(fmt(a[k]) == v for k, v in row.items()), key, "BASELINE_METRICS")
