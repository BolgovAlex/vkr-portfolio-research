"""Денежное разложение и просадка по готовому годовому ряду."""

from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction


MICRO = 1_000_000
START_NAV = 100_000 * MICRO
BP = 10_000
START_DATE = "2019-12-31"
MONTH_DAYS = (
    "02 03 06 07 08 09 10 13 14 15 16 17 21 22 23 24 27 28 29 30 31",
    "03 04 05 06 07 10 11 12 13 14 18 19 20 21 24 25 26 27 28",
    "02 03 04 05 06 09 10 11 12 13 16 17 18 19 20 23 24 25 26 27 30 31",
    "01 02 03 06 07 08 09 13 14 15 16 17 20 21 22 23 24 27 28 29 30",
    "01 04 05 06 07 08 11 12 13 14 15 18 19 20 21 22 26 27 28 29",
    "01 02 03 04 05 08 09 10 11 12 15 16 17 18 19 22 23 24 25 26 29 30",
    "01 02 06 07 08 09 10 13 14 15 16 17 20 21 22 23 24 27 28 29 30 31",
    "03 04 05 06 07 10 11 12 13 14 17 18 19 20 21 24 25 26 27 28 31",
    "01 02 03 04 08 09 10 11 14 15 16 17 18 21 22 23 24 25 28 29 30",
    "01 02 05 06 07 08 09 12 13 14 15 16 19 20 21 22 23 26 27 28 29 30",
    "02 03 04 05 06 09 10 11 12 13 16 17 18 19 20 23 24 25 27 30",
    "01 02 03 04 07 08 09 10 11 14 15 16 17 18 21 22 23 24 28 29 30",
)
DATES = tuple(
    f"2020-{month:02d}-{day}"
    for month, days in enumerate(MONTH_DAYS, start=1)
    for day in days.split()
)
NAV_DATES = (START_DATE, *DATES)
FIELDS = ("price_micro", "earned_micro", "cost_micro")
AMOUNT_FIELDS = ("nav_micro", *FIELDS)
SIGNED_FIELDS = ("price_micro", "earned_micro", "fee_effect_micro")
LOG_FIELDS = ("price", "earned", "cost")


def fixed(value, places=6):
    """Форматировать точную дробь с округлением HALF_EVEN."""
    scale = 10**places
    units = round(value * scale)
    whole, tail = divmod(abs(units), scale)
    sign = "-" if units < 0 else ""
    return f"{sign}{whole}.{tail:0{places}d}"


def failure(status, boundary, reason):
    return {"status": status, "reason": f"{boundary}: {reason}"}


def check_dates(rows):
    rank = {date: index for index, date in enumerate(DATES)}
    seen = set()
    previous = -1
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            return failure("STOP", f"row {index}", "expected an object")
        date = row.get("date")
        if date is None:
            continue
        if not isinstance(date, str) or date not in rank:
            return failure("STOP", f"row {index}", "foreign or invalid date")
        if date in seen:
            return failure("STOP", date, "duplicate date")
        if rank[date] < previous:
            return failure("STOP", date, "date out of order")
        previous = rank[date]
        seen.add(date)

    if len(rows) > len(DATES):
        return failure("STOP", "rows", "more rows than calendar dates")
    return next(
        (failure("UNKNOWN", date, "missing date") for date in DATES if date not in seen),
        None,
    )


def log_days(nav, movements):
    """Вклады в б.п. как точные дроби от конечного представления логарифмов."""
    largest_movement = max(abs(amount) for day in movements for amount in day)
    precision = Decimal(max(max(nav), largest_movement)).adjusted() + 71
    with localcontext(Context(prec=precision, rounding=ROUND_HALF_EVEN)):
        levels = [
            Fraction((Decimal(value) / START_NAV).ln()) * BP if value else None
            for value in nav
        ]

    days = []
    for t, (price, earned, cost) in enumerate(movements, start=1):
        left, right = levels[t - 1], levels[t]
        if left is None or right is None:
            days.append(None)
            continue
        delta = nav[t] - nav[t - 1]
        net = right - left
        coefficient = net / delta if delta else Fraction(BP, nav[t - 1])
        days.append((net, price * coefficient, earned * coefficient, -cost * coefficient))
    return levels[-1], days


def drawdown(nav):
    peak, high, low = 0, None, None
    depth = Fraction(0)
    for t, value in enumerate(nav[1:], start=1):
        if value >= nav[peak]:
            peak = t
            continue
        loss = Fraction(nav[peak] - value, nav[peak])
        if loss > depth:
            high, low, depth = peak, t, loss
    if low is None:
        return depth, high, low, None
    recovery = next((t for t in range(low + 1, len(nav)) if nav[t] >= nav[high]), None)
    return depth, high, low, recovery


def episode_leg(nav, movements, start, end, peak):
    price, earned, cost = (sum(column) for column in zip((0, 0, 0), *movements[start:end]))
    amounts = dict(zip(SIGNED_FIELDS, (price, earned, -cost)))
    amounts["net_micro"] = nav[end] - nav[start]
    return {
        "from_date": NAV_DATES[start],
        "to_date": NAV_DATES[end],
        "transitions": end - start,
        "signed_micro": amounts,
        "fraction_of_peak": {
            field.removesuffix("_micro"): str(Fraction(value, nav[peak]))
            for field, value in amounts.items()
        },
    }


def process(request):
    if not isinstance(request, dict) or request.get("op") != "drawdown":
        return failure("STOP", "op", "expected drawdown")
    if request.get("model") not in ("H", "B", "M"):
        return failure("STOP", "model", "expected H, B or M")
    if request.get("regime") not in ("0", "1", "2"):
        return failure("STOP", "regime", "expected string 0, 1 or 2")
    complete = request.get("complete")
    if type(complete) is not bool:
        return failure("STOP", "complete", "expected bool")
    if not complete:
        return failure("UNKNOWN", "complete", "annual series incomplete")

    rows = request.get("rows")
    if rows is None:
        return failure("UNKNOWN", DATES[0], "missing rows")
    if not isinstance(rows, list):
        return failure("STOP", "rows", "expected a list")
    invalid = check_dates(rows)
    if invalid is not None:
        return invalid

    nav = [START_NAV]
    movements = []
    for date, row in zip(DATES, rows):
        observations = [row.get(field) for field in AMOUNT_FIELDS]
        for field, value in zip(AMOUNT_FIELDS, observations):
            if value is None:
                continue
            if type(value) is not int or (field != "price_micro" and value < 0):
                return failure("STOP", f"{date}/{field}", "invalid micro amount")
        if None in observations:
            field = AMOUNT_FIELDS[observations.index(None)]
            return failure("UNKNOWN", f"{date}/{field}", "missing observation")
        balance, price, earned, cost = observations
        if balance != nav[-1] + price + earned - cost:
            return failure("STOP", date, "NAV does not match previous NAV + price + earned - cost")
        nav.append(balance)
        movements.append((price, earned, cost))

    terminal_log, days = log_days(nav, movements)
    attribution = None
    log_residual = None
    if all(day is not None for day in days):
        contributions = [sum(column) for column in zip(*days)]
        attribution = {name: fixed(value) for name, value in zip(LOG_FIELDS, contributions[1:])}
        log_residual = str(sum(contributions[1:]) - terminal_log)
    else:
        terminal_log = None

    depth, peak, trough, recovery = drawdown(nav)
    episode = None
    if peak is not None:
        episode = {
            "peak_nav_micro": nav[peak],
            "trough_nav_micro": nav[trough],
            "fall": episode_leg(nav, movements, peak, trough, peak),
            "rebound_observed": episode_leg(
                nav, movements, trough, len(DATES) if recovery is None else recovery, peak
            ),
            "recovery_right_censored": recovery is None,
        }
    return {
        "status": "OK",
        "terminal_micro": nav[-1],
        **{field: sum(column) for field, column in zip(FIELDS, zip(*movements))},
        "return_bp": str(Fraction(BP * (nav[-1] - START_NAV), START_NAV)),
        "first_zero_nav_date": next((date for date, value in zip(NAV_DATES, nav) if value == 0), None),
        "log_bp": None if terminal_log is None else fixed(terminal_log),
        "log_contribution_bp": attribution,
        "log_identity_residual_exact_bp": log_residual,
        "max_drawdown_bp": str(BP * depth),
        "peak_date": None if peak is None else NAV_DATES[peak],
        "trough_date": None if trough is None else NAV_DATES[trough],
        "recovery_date": None if recovery is None else NAV_DATES[recovery],
        "episode": episode,
    }
