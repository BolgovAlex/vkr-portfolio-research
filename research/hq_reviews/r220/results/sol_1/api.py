"""Двенадцать направлений практического сравнения и прямой эффект S01"""

from decimal import Decimal as D, localcontext
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r220 import feed


HURDLE = D("1.005")
TURN_LIMIT = D(25)
DD_LIMIT = D(5)
DIRECTIONS = tuple(
    direction
    for pair in feed.PAIRS
    for direction in (pair, "-".join(reversed(pair.split("-"))))
)
with localcontext() as ctx:
    ctx.prec = 60
    DELTA = HURDLE.ln() * 10_000 / 12


def _decimal(value):
    if value is None or value == "":
        return None
    v = D(value)
    feed.require(v.is_finite(), "конечное число")
    return v


def _number(value):
    if value is None:
        return None
    whole, _, frac = format(value if value else D(0), "f").partition(".")
    return f"{whole}.{frac.ljust(8, '0')}"


def _book(source):
    nav, turn, dd = (_decimal(source.get(k)) for k in ("nav_usd", "turn_pct", "dd_pct"))
    feed.require(nav is None or nav > 0, "капитал")
    feed.require(turn is None or turn >= 0, "оборот")
    feed.require(dd is None or 0 <= dd <= 100, "просадка")
    return nav, turn, dd


def _sub(a, b):
    return None if a is None or b is None else a - b


def _joint(checks):
    if False in checks:
        return False
    return True if None not in checks else None


def _growth_inputs(left, right, years):
    if left is None or right is None or years is None:
        return None, None, None, None
    exponent = D(years.denominator) / years.numerator
    year_pct = ((left / right) ** exponent - 1) * 100
    ratio = (Fraction(left) / Fraction(right)) ** years.denominator
    threshold = Fraction(HURDLE) ** years.numerator
    growth_ok = ratio >= threshold
    control_ok = 1 / ratio >= threshold
    target = HURDLE ** (D(years.numerator) / years.denominator)
    shortfall = D(0) if growth_ok else max(D(0), right * target - left)
    return year_pct, growth_ok, control_ok, shortfall


def _direct(source, reverse, growth_ok, control_ok):
    if source.get("status") != "AVAILABLE":
        return dict(status="UNKNOWN", growth_rule="UNKNOWN", reason="NO_DIRECT_INTERVAL")
    interval = source.get("interval_bp") or {}
    lo, hi = (_decimal(interval.get(edge)) for edge in ("low", "high"))
    block = source.get("block_months")
    if lo is None or hi is None or block is None:
        return dict(status="UNKNOWN", growth_rule="UNKNOWN", reason="MISSING_INTERVAL_INPUT")
    feed.require(lo <= hi and block == 6, "прямой интервал")
    if reverse:
        lo, hi = hi.copy_negate(), lo.copy_negate()
    result = dict(status="AVAILABLE", block_months=block, interval_bp=dict(low=_number(lo), high=_number(hi)))
    if growth_ok is None or control_ok is None:
        result.update(growth_rule="UNKNOWN", reason="MISSING_POINT_EFFECT")
    elif growth_ok and lo > 0:
        result["growth_rule"] = "CANDIDATE_ADVANTAGE"
    elif DELTA.copy_negate() < lo <= hi < DELTA:
        result["growth_rule"] = "PRACTICALLY_EQUAL"
    elif control_ok and hi < 0:
        result["growth_rule"] = "CONTROL_ADVANTAGE"
    else:
        result["growth_rule"] = "INCONCLUSIVE"
    return result


def _dominates(nav_delta, turn, dd):
    differences = (nav_delta, None if turn is None else -turn, None if dd is None else -dd)
    if any(v is not None and v < 0 for v in differences):
        return False
    if None in differences:
        return None
    return any(v > 0 for v in differences)


def _direction(left, right, years, source, reverse):
    nav_l, turn_l, dd_l = left
    nav_r, turn_r, dd_r = right
    turn, dd = _sub(turn_l, turn_r), _sub(dd_l, dd_r)
    year_pct, growth_ok, control_ok, shortfall = _growth_inputs(nav_l, nav_r, years)
    turn_ok = None if turn is None else turn <= TURN_LIMIT
    dd_ok = None if dd is None else dd <= DD_LIMIT
    checks = dict(growth=growth_ok, turn=turn_ok, dd=dd_ok)
    return dict(
        year_pct=_number(year_pct), turn_pp=_number(turn), dd_pp=_number(dd),
        growth_ok=growth_ok, turn_ok=turn_ok, dd_ok=dd_ok, joint=_joint(tuple(checks.values())),
        failed=[k for k, ok in checks.items() if ok is False],
        unknown=[k for k, ok in checks.items() if ok is None],
        shortfall_usd=_number(shortfall),
        direct=_direct(source, reverse, growth_ok, control_ok),
        dominates=_dominates(_sub(nav_l, nav_r), turn, dd),
    )


def decision(c):
    """Три описательных условия и отдельный вывод прямого интервала"""
    months = c.get("months")
    if months is not None:
        feed.require(type(months) is int and months > 0, "число месяцев")
    if c.get("id") in feed.SPECS:
        end, n, _, _ = feed.SPECS[c["id"]]
        for field, expected in (("start", feed.START), ("end", end), ("months", n), ("fee_bp", 3)):
            feed.require(c.get(field) is None or c[field] == expected, "версия пути")
    opened = _decimal(c.get("open_usd"))
    feed.require(opened is None or opened == 100_000, "начальный капитал")

    years = None if months is None else Fraction(months, 12)
    books = c.get("books") or {}
    pairs = c.get("pairs") or {}
    directions = {}
    with localcontext() as ctx:
        ctx.prec = 60
        metrics = {k: _book(books.get(k) or {}) for k in feed.BOOKS}
        for pair in feed.PAIRS:
            l, r = pair.split("-")
            interval = (pairs.get(pair) or {}).get("direct_interval") or {}
            directions[pair] = _direction(metrics[l], metrics[r], years, interval, reverse=False)
            directions[f"{r}-{l}"] = _direction(metrics[r], metrics[l], years, interval, reverse=True)

    result = dict(
        status="OK", months=months, directions=directions,
        adaptive_year_var=dict(status="UNKNOWN", reason="NO_ADAPTIVE_RISK_ESTIMATE"),
        independent_confirmation=dict(status="UNKNOWN", reason="NO_INDEPENDENT_SAMPLE"),
    )
    if any(row["unknown"] for row in directions.values()):
        result.update(status="UNKNOWN", reason="MISSING_PRACTICAL_INPUT")
    return result


def _bridge(strict, flat):
    records = {name: (strict[name], flat[name]) for name in DIRECTIONS}
    practical, practical_direct, dominant, possible_dominant = [], [], [], []
    for name, (left, right) in records.items():
        if left["joint"] is True and right["joint"] is True:
            practical.append(name)
            if all(row["direct"]["growth_rule"] == "CANDIDATE_ADVANTAGE" for row in (left, right)):
                practical_direct.append(name)
        joint_dominance = _joint((left["dominates"], right["dominates"]))
        if joint_dominance is True:
            dominant.append(name)
        elif joint_dominance is None:
            possible_dominant.append(name)

    dominated = {name.split("-")[1] for name in dominant}
    unresolved = {name.split("-")[1] for name in possible_dominant} - dominated
    partial = bool(unresolved) or any(
        _joint((left["joint"], right["joint"])) is None for left, right in records.values()
    )
    result = dict(
        status="UNKNOWN" if partial else "OK",
        practical_both=practical, practical_and_direct_both=practical_direct,
        dominance_both=dominant,
        nondominated=[k for k in feed.BOOKS if k not in dominated and k not in unresolved],
        unresolved_dominance=[k for k in feed.BOOKS if k in unresolved],
    )
    if partial:
        result["reason"] = "MISSING_PRACTICAL_OR_DOMINANCE_INPUT"
    return result


def _display(value):
    return "UNKNOWN" if value is None else f"{D(value):,.4f}".replace(",", " ").replace(".", ",")


def _panel(cases, bridge):
    names = {
        True: "Да", False: "Нет", None: "UNKNOWN",
        "CANDIDATE_ADVANTAGE": "Выше",
        "CONTROL_ADVANTAGE": "Ниже",
        "PRACTICALLY_EQUAL": "Практически равно",
        "INCONCLUSIVE": "Неопределенно",
        "UNKNOWN": "UNKNOWN",
    }
    rows = []
    for direction in DIRECTIONS:
        strict, flat = (cases[k]["directions"][direction] for k in ("STRICT", "FLAT"))
        numeric = [f'{_display(strict[k])} / {_display(flat[k])}' for k in ("year_pct", "turn_pp", "dd_pp")]
        joint = " / ".join(names[row["joint"]] for row in (strict, flat))
        direct = " / ".join(names[row["direct"]["growth_rule"]] for row in (strict, flat))
        rows.append([direction, *numeric, joint, direct])
    count = len(bridge["practical_both"])
    confirmed = len(bridge["practical_and_direct_both"])
    return dict(
        title="Практические условия и прямой статистический результат",
        answer=(
            f"Прохождение трех условий на обоих сроках установлено для {count} из 12 направлений. "
            f"Из них прямое статистическое преимущество на обоих сроках установлено для {confirmed}"
        ),
        columns=[
            "Направление", "Рост, % в год", "Оборот, п.п.", "Просадка, п.п.",
            "Три условия", "Эффект прямого интервала",
        ],
        rows=rows,
        note=(
            "В каждой ячейке сначала STRICT (270 месяцев), затем условный FLAT (300). "
            "Рост по отношению капиталов, две разности слева минус справа. Пороги включают "
            "0,5% роста за год, не более 25 п.п. лишнего оборота и 5 п.п. лишней просадки. "
            "Прямой парный интервал на тарифе 3 б.п. на сторону"
        ),
    )


def study():
    cases = {c["id"]: decision(c) for c in feed.cases()}
    bridge = _bridge(cases["STRICT"]["directions"], cases["FLAT"]["directions"])
    summary = dict(
        directions_per_case=len(DIRECTIONS),
        practical_both_count=len(bridge["practical_both"]),
        practical_and_direct_both_count=len(bridge["practical_and_direct_both"]),
        practical_both=bridge["practical_both"],
        practical_and_direct_both=bridge["practical_and_direct_both"],
        nondominated=bridge["nondominated"],
        scope="Описательный отбор на двух вложенных сроках одного опыта на долях при 3 б.п. на сторону",
    )
    return dict(cases=cases, bridge=bridge, summary=summary, panel=_panel(cases, bridge))
