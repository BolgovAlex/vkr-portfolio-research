"""Сравнение оценок с открытыми правами и условной платежной оценки."""

from decimal import Decimal, localcontext

from ledger import FEES, MODELS, PAIRS, PERIODS, SCOPE


def log_bp(numerator, denominator):
    with localcontext() as context:
        context.prec = 55
        return (Decimal(numerator) / Decimal(denominator)).ln() * 10_000


def sign(value):
    return (value > 0) - (value < 0)


def compare(levels, fee, pair, start, end):
    left, right = pair
    a, b = (levels[fee, end, m] for m in pair)
    a0, b0 = (levels[fee, start, m] for m in pair)
    mark = (a.nav - a0.nav) - (b.nav - b0.nav)
    proxy = (a.proxy - a0.proxy) - (b.proxy - b0.proxy)
    final_only = (a.proxy - a0.nav) - (b.proxy - b0.nav)
    mark_ratio = a.nav * b0.nav, b.nav * a0.nav
    proxy_ratio = a.proxy * b0.proxy, b.proxy * a0.proxy
    mark_bp = log_bp(*mark_ratio)
    proxy_bp = log_bp(*proxy_ratio)
    effect_bp = log_bp(proxy_ratio[0] * mark_ratio[1], proxy_ratio[1] * mark_ratio[0])
    return dict(
        scope=SCOPE, fee_bp=fee, pair=f"{left}-{right}", status="FIXED", start=start, end=end,
        opening_rights_gap_micro=a0.rights - b0.rights, ending_rights_gap_micro=a.rights - b.rights,
        mark_gap_micro=mark, payment_proxy_gap_micro=proxy, payment_proxy_effect_micro=proxy - mark,
        mark_gap_bp=mark_bp, payment_proxy_gap_bp=proxy_bp, payment_proxy_effect_bp=effect_bp,
        final_only_gap_micro=final_only, final_only_gap_bp=log_bp(a.proxy * b0.nav, b.proxy * a0.nav),
        final_only_minus_proper_micro=final_only - proxy,
        final_only_minus_proper_bp=log_bp(a0.proxy * b0.nav, b0.proxy * a0.nav),
    )


def zero_contacts(series):
    """Переходы между ненулевыми знаками и отрезки наблюдаемого равенства."""
    previous = None
    equality = []
    rows = []
    for date, value in series:
        current_sign = sign(value)
        if current_sign == 0:
            equality.append(date)
            continue
        if equality:
            rows.append(dict(kind="EQUAL_CLOSES", from_date=equality[0], to_date=equality[-1],
                             before_close=previous[0] if previous else None, after_close=date,
                             sign_before=previous[1] if previous else None, sign_after=current_sign))
        if previous and previous[1] != current_sign:
            rows.append(dict(kind="CROSS_VIA_EQUAL_CLOSE" if equality else "CROSS_BETWEEN_CLOSES",
                             from_date=previous[0], to_date=date, before_close=previous[0], after_close=date,
                             sign_before=previous[1], sign_after=current_sign))
        previous = date, current_sign
        equality = []
    if equality:
        rows.append(dict(kind="EQUAL_CLOSES", from_date=equality[0], to_date=equality[-1],
                         before_close=previous[0] if previous else None, after_close=None,
                         sign_before=previous[1] if previous else None, sign_after=None))
    return rows


def comparison_tables(dates, levels, active):
    accounts, daily, monthly, crossings, peaks = [], [], [], [], []
    for fee in FEES:
        for date in dates:
            for model in MODELS:
                book = levels[fee, date, model]
                accounts.append(dict(
                    scope=SCOPE, fee_bp=fee, model=model, mode="MARK", date=date, status="FIXED",
                    mark_micro=book.nav, rights_micro=book.rights, payment_proxy_micro=book.proxy,
                    open_count=len(active[date]), zero_open_count=sum(e.grants[model] == 0 for e in active[date]),
                ))
        for pair in PAIRS:
            for period, start, end in PERIODS:
                path = [dict(period=period, **compare(levels, fee, pair, start, t)) for t in dates if start <= t <= end]
                endpoint = path[-1].copy()
                if period == "FULL":
                    daily.extend(path)
                    with localcontext() as context:
                        context.prec = 55
                        for field in ("mark_gap_bp", "payment_proxy_gap_bp", "payment_proxy_effect_bp"):
                            endpoint[f"mean_{field}"] = endpoint[field] / 2
                monthly.append(endpoint)
                common = dict(scope=SCOPE, fee_bp=fee, pair="-".join(pair), period=period, status="FIXED")
                for measure in ("mark_gap_micro", "payment_proxy_gap_micro", "payment_proxy_effect_micro",
                                "mark_gap_bp", "payment_proxy_gap_bp", "payment_proxy_effect_bp"):
                    # От равного старта знаки стоимостей и логарифмов совпадают
                    if period in ("JAN", "FULL") and measure in ("mark_gap_bp", "payment_proxy_gap_bp"):
                        continue
                    for row in zero_contacts((row["end"], row[measure]) for row in path):
                        crossings.append(dict(**common, series=measure, **row))
                for measure in ("payment_proxy_effect_micro", "payment_proxy_effect_bp"):
                    peak = max(abs(row[measure]) for row in path)
                    for row in path:
                        if abs(row[measure]) == peak:
                            peaks.append(dict(peak_measure=measure, **row))
    return daily, accounts, monthly, crossings, peaks
