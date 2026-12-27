"""Сводки по сопоставимым закрытиям и разложение разностей."""

from datetime import date
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction

from journal import MICRO, MODELS, REGIMES, SOURCE, START, START_DATE, require


BP = 10_000
COMPONENTS = ("price", "earned", "fee_effect", "net")
PAIRS = (("B", "M"), ("H", "M"), ("B", "H"))


def fixed(value, places=6):
    units = round(value * 10**places)
    whole, tail = divmod(abs(units), 10**places)
    return ("-" if units < 0 else "") + f"{whole}.{tail:0{places}d}"


def start_bp(micro):
    return str(Fraction(micro * BP, START))


def money_rows(rows):
    return [(*day.changes, sum(day.changes)) for day in rows]


def sum_columns(rows):
    return tuple(map(sum, zip(*rows, strict=True)))


def log_rows(rows):
    if any(day.nav == 0 for day in rows):
        return None
    with localcontext(Context(prec=90, rounding=ROUND_HALF_EVEN)):
        levels = [Fraction(0), *(Fraction((Decimal(day.nav) / START).ln()) * BP for day in rows)]
    prior = START
    output = []
    for t, day in enumerate(rows):
        log_change = levels[t + 1] - levels[t]
        delta = day.nav - prior
        coefficient = log_change / delta if delta else Fraction(BP, prior)
        output.append((*(coefficient * value for value in day.changes), log_change))
        prior = day.nav
    return output


def drawdown(rows):
    timeline = (START_DATE, *(day.date for day in rows))
    nav = (START, *(day.nav for day in rows))
    peak, high, low = 0, None, None
    largest = Fraction(0)
    for t, value in enumerate(nav[1:], start=1):
        if value >= nav[peak]:
            peak = t
            continue
        depth = Fraction(nav[peak] - value, nav[peak])
        if depth > largest:
            high, low, largest = peak, t, depth
    if low is None:
        return {
            "depth_bp": "0", "peak_date": None, "trough_date": None, "recovery_date": None,
            "recovery_right_censored": False, "post_trough_transitions": None,
            "post_trough_calendar_days": None,
        }
    recovery = next((t for t in range(low + 1, len(nav)) if nav[t] >= nav[high]), None)
    observed = len(nav) - 1 if recovery is None else recovery
    elapsed = date.fromisoformat(timeline[observed]) - date.fromisoformat(timeline[low])
    return {
        "depth_bp": str(BP * largest),
        "peak_date": timeline[high],
        "peak_nav_micro": nav[high],
        "trough_date": timeline[low],
        "trough_nav_micro": nav[low],
        "trough_loss_micro": nav[high] - nav[low],
        "recovery_date": None if recovery is None else timeline[recovery],
        "recovery_right_censored": recovery is None,
        "observed_to": timeline[observed],
        "post_trough_transitions": observed - low,
        "post_trough_calendar_days": elapsed.days,
    }


def book_summary(book, rows, logs):
    end = rows[-1]
    scope = "INTERMEDIATE"
    if end.date == book.last.date:
        scope = "YEAR_TERMINAL" if book.status == "COMPLETE" else "STOP_CLOSE"
    money = dict(zip(COMPONENTS, sum_columns(money_rows(rows)), strict=True))
    return {
        "status": "OK",
        "scope": scope,
        "nav_micro": end.nav,
        "change_micro": end.nav - START,
        "loss_from_start_micro": START - end.nav,
        "return_bp_from_start": start_bp(end.nav - START),
        "money_micro": money,
        "log_bp": None if logs is None else fixed(sum(row[-1] for row in logs)),
        "drawdown": drawdown(rows),
    }


def difference(left, right):
    return [tuple(x - y for x, y in zip(l, r, strict=True)) for l, r in zip(left, right, strict=True)]


def pair_summary(left, right, left_logs, right_logs):
    money = dict(zip(COMPONENTS, sum_columns(difference(money_rows(left), money_rows(right))), strict=True))
    boundary = left[-1].date
    require(boundary == right[-1].date, boundary, "different pair endpoints")
    require(money["net"] == left[-1].nav - right[-1].nav, boundary, "pair NAV does not reconcile")
    logs, error = None, None
    if left_logs is not None and right_logs is not None:
        totals = sum_columns(difference(left_logs, right_logs))
        error = str(sum(totals[:-1]) - totals[-1])
        logs = dict(zip(COMPONENTS, map(fixed, totals), strict=True))
    return {
        "status": "OK",
        "difference_micro": money,
        "bp_from_start": {key: start_bp(value) for key, value in money.items()},
        "difference_log_bp": logs,
        "log_identity_residual_exact_bp": error,
    }


def summaries_for_regime(books, regime, count):
    selected, logs, metrics = {}, {}, {}
    for model in MODELS:
        book = books[regime, model]
        if len(book.closes) < count:
            metrics[model] = {
                "status": "UNKNOWN", "scope": "NO_OBSERVATION", "reason": book.reason,
                "available_to": book.last.date, "terminal_micro": None,
            }
            continue
        rows = book.closes[:count]
        selected[model] = rows
        logs[model] = log_rows(rows)
        metrics[model] = book_summary(book, rows, logs[model])

    pairs = {}
    for left, right in PAIRS:
        name = f"{left}-{right}"
        absent = [model for model in (left, right) if model not in selected]
        if absent:
            pairs[name] = {"status": "UNKNOWN", "missing_models": absent}
        else:
            pairs[name] = pair_summary(selected[left], selected[right], logs[left], logs[right])
    return {"books": metrics, "pairs": pairs}


def window(dates, books, name, regimes, end, kind):
    count = dates.index(end) + 1
    return {
        "key": name, "kind": kind, "start_date": START_DATE, "end_date": end, "transitions": count,
        "regimes": {regime: summaries_for_regime(books, regime, count) for regime in regimes},
    }


def rank_days(dates, values, show):
    amounts = [day[-1] for day in values]
    indices = sorted(range(len(dates)), key=lambda i: (-abs(amounts[i]), dates[i]))[:3]
    denominator = sum(map(abs, amounts))
    numerator = sum(abs(amounts[i]) for i in indices)
    return {
        "top": [
            {"date": dates[i], **dict(zip(COMPONENTS, map(show, values[i]), strict=True))}
            for i in indices
        ],
        "absolute_sum": show(denominator),
        "top_absolute_sum": show(numerator),
        "top_share": None if not denominator else str(Fraction(numerator, denominator)),
    }


def full_bh(books, dates):
    left, right = (books["2", model].closes for model in ("B", "H"))
    money = difference(money_rows(left), money_rows(right))
    left_logs, right_logs = log_rows(left), log_rows(right)
    logs = None if left_logs is None or right_logs is None else difference(left_logs, right_logs)
    daily = []
    for i, t in enumerate(dates):
        money_columns = {f"{key}_micro": value for key, value in zip(COMPONENTS, money[i], strict=True)}
        logs_columns = {
            f"{key}_log_bp": None if logs is None else fixed(logs[i][col])
            for col, key in enumerate(COMPONENTS)
        }
        daily.append({
            "date": t, **money_columns, "net_bp_from_start": start_bp(money[i][-1]),
            "nav_gap_micro": left[i].nav - right[i].nav, **logs_columns,
        })
    return {
        "regime": "2", "pair": "B-H",
        "money_micro": rank_days(dates, money, int),
        "log_bp": None if logs is None else rank_days(dates, logs, fixed),
    }, daily


def analyze(dates, books, weights, risk):
    common = {regime: min(books[regime, model].last.date for model in MODELS) for regime in REGIMES}
    windows = [
        window(dates, books, f"regime_{regime}_common", (regime,), common[regime], "COMMON_CLOSE")
        for regime in REGIMES
    ]
    windows.append(window(dates, books, "all_common", REGIMES, min(common.values()), "COMMON_CLOSE"))
    windows.append(window(dates, books, "regime_2_full", ("2",), dates[-1], "YEAR_TERMINAL"))
    require(
        all(books["2", model].status == "COMPLETE" for model in ("B", "H")),
        "2/B-H", "two full paths required",
    )
    top, daily = full_bh(books, dates)
    states = {}
    annual = {}
    for regime, model in books:
        book = books[regime, model]
        complete = book.status == "COMPLETE"
        states[f"{regime}/{model}"] = {
            "regime": regime, "model": model, "path_status": book.status, "reason": book.reason,
            "last_verified": book.last.date, "last_nav_micro": book.last.nav,
            "observed_transitions": len(book.closes), "unfilled_required_sales": book.blocked_exits,
            "annual_status": "OK" if complete else "UNKNOWN",
            "terminal_micro": book.last.nav if complete else None,
        }
    for model in MODELS:
        observed = sum(Fraction(weights[r]) for r in REGIMES if books[r, model].status == "COMPLETE")
        source_risk = risk[model]
        require(str(1 - observed) == source_risk["missing_mass"], model, "year coverage differs from risk manifest")
        annual[model] = {
            "risk_status": source_risk["verdict"], "observed_mass": str(observed),
            "missing_mass": source_risk["missing_mass"],
        }
    summary = {
        "source_commit": SOURCE,
        "scope": "US_M04_CONDITIONAL",
        "year_start": START_DATE,
        "year_end": dates[-1],
        "start_nav_micro": START,
        "micro_per_usd": MICRO,
        "bp_per_unit_return": BP,
        "weights": weights,
        "complete_paths": sum(book.status == "COMPLETE" for book in books.values()),
        "stopped_paths": sum(book.status == "STOP" for book in books.values()),
        "observed_transitions": sum(len(book.closes) for book in books.values()),
        "unfilled_required_sales_at_stops": sum(book.blocked_exits for book in books.values()),
        "annual_risk": annual,
        "paths": states,
        "views": windows,
        "full_daily_B_minus_H": top,
    }
    return summary, daily
