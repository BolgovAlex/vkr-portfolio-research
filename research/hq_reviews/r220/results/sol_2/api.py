"""Таблица счетов США и календарное разложение относительного роста."""

import sys
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r220 import feed


BP = 10000
PCT = 100
ANNUAL_FACTOR = Fraction(201, 200)
DD_TOL = Decimal("1e-8")
METRICS = ("nav_usd", "cagr_pct", "dd_pct", "marks_dd_pct", "turn_pct", "fees_usd")
FOCUS = ("B-M", "H-M")
END_2019 = "2019-12-31"
END_2020 = "2020-12-31"
ENDPOINT_MONTHS = (270, 6, 12, 12)


def _problem(status, reason):
    return {"status": status, "reason": reason}


def _severity(statuses):
    if "STOP" in statuses:
        return "STOP"
    return "UNKNOWN" if "UNKNOWN" in statuses else "OK"


def _number(value):
    if value in ("UNKNOWN", None, ""):
        raise KeyError("значение")
    result = Decimal(value)
    feed.require(result.is_finite(), "числовой формат")
    return result


def _text(number):
    whole, _, fraction = format(number if number else number.copy_abs(), "f").partition(".")
    return f"{whole}.{fraction.ljust(8, '0')}"


def _rational_as_decimal(value):
    return Decimal(value.numerator) / value.denominator


def _log_bp(ratio):
    return _rational_as_decimal(ratio).ln() * BP


def _excess_pct(ratio):
    return _rational_as_decimal((ratio - 1) * PCT)


def _direction(ratio):
    return int(ratio > 1) - int(ratio < 1)


def _count(value, months):
    if value in (None, "UNKNOWN"):
        return "UNKNOWN"
    feed.require(type(value) is int and 0 <= value <= months, "счетчик восстановления")
    return value


def _book(row, c, opening, wait):
    points = row["points"]
    expected = feed.SPECS[c["id"]][3]
    if row["status"] == "UNKNOWN" or points is None or len(points) < expected:
        raise KeyError("календарные отметки")
    dates = [point["date"] for point in points]
    feed.require(
        row["status"] == "OK" and len(points) == expected
        and dates == sorted(set(dates)) and (dates[0], dates[-1]) == (c["start"], c["end"]),
        "календарь книги",
    )
    amounts = [_number(point["nav_usd"]) for point in points]
    metrics = {name: _number(row[name]) for name in METRICS}
    depths = [_number(point["dd_pct"]) for point in points]
    feed.require(
        min(amounts) > 0 and amounts[0] == opening and amounts[-1] == metrics["nav_usd"],
        "границы капитала",
    )
    gap = metrics["dd_pct"] - metrics["marks_dd_pct"]
    feed.require(
        min(depths) >= 0 and abs(max(depths) - metrics["marks_dd_pct"]) <= DD_TOL and gap >= -DD_TOL,
        "глубина просадки",
    )
    below = _count(wait.get("below"), c["months"])
    recovery = _count(wait.get("recovery"), c["months"])
    return {
        "status": "OK",
        **{name: _text(value) for name, value in metrics.items()},
        "marks_below": sum(depth > 0 for depth in depths),
        "dd_hidden_pp": _text(max(Decimal(0), gap)),
        "months_below": below,
        "max_recovery": recovery,
        "points": [
            {"date": date, "nav_usd": _text(amount), "index_100": _text(PCT * amount / opening),
             "dd_pct": _text(depth)}
            for date, amount, depth in zip(dates, amounts, depths)
        ],
    }


def _pair_values(row):
    return {"status": "OK", **{key: _text(_number(row[key])) for key in ("delta_usd", "year_pct")}}


def account(c, ref):
    """Таблица и календарные точки одного срока."""
    try:
        opening = _number(c["open_usd"])
        end, months, ready, _ = feed.SPECS[c["id"]]
        feed.require(
            (c["start"], c["end"], c["months"], c["ready"], c["cash"], _number(c["fee_bp"]), opening)
            == (feed.START, end, months, ready, months - ready, Decimal(3), Decimal(100000)),
            "несогласованный срок",
        )
        wait = (ref.get("wait") or {}) if c["id"] == "STRICT" else {}
        if wait:
            feed.require((wait["scope"], wait["months"]) == ("US_DEVELOPMENT_STRICT", months),
                         "срок восстановления")
        wait_books = wait.get("books", {})
    except KeyError:
        return _problem("UNKNOWN", "нет части календаря счета") | {"months": c.get("months", "UNKNOWN")}
    except (ValueError, ArithmeticError, TypeError):
        return _problem("STOP", "противоречие срока или базы") | {"months": c.get("months", "UNKNOWN")}

    books = {}
    pairs = {}
    with localcontext() as ctx:
        ctx.prec = 60
        for name in feed.BOOKS:
            try:
                books[name] = _book(c["books"][name], c, opening, wait_books.get(name, {}))
            except KeyError:
                books[name] = _problem("UNKNOWN", "нет части оценок книги")
            except (ValueError, ArithmeticError, TypeError):
                books[name] = _problem("STOP", "противоречие оценок книги")
        for pair in feed.PAIRS:
            try:
                pairs[pair] = _pair_values(c["pairs"][pair])
            except KeyError:
                pairs[pair] = _problem("UNKNOWN", "нет сравнения пары")
            except (ValueError, ArithmeticError, TypeError):
                pairs[pair] = _problem("STOP", "противоречие сравнения пары")
    status = _severity([row["status"] for row in (*books.values(), *pairs.values())])
    result = {
        "status": status, "months": months, "start": c["start"], "end": end,
        "open_usd": _text(opening), "books": books, "pairs": pairs,
    }
    if status != "OK":
        result["reason"] = "см. статусы книг и пар"
    return result


def _anchors(strict, flat, name):
    s = strict["books"][name]
    f = flat["books"][name]
    before = {point["date"]: _number(point["nav_usd"]) for point in s["points"]}
    after = {point["date"]: _number(point["nav_usd"]) for point in f["points"]}
    feed.require(
        all(value == after[date] for date, value in before.items() if date != strict["end"]),
        "ранние отметки двух сроков",
    )
    feed.require(strict["start"] == flat["start"], "общий старт")
    return tuple(
        Fraction(value) for value in (
            before[strict["start"]], before[strict["end"]], after[END_2019], after[END_2020], after[flat["end"]],
        )
    )


def _bridge_pair(left, right, threshold):
    ratios = tuple(a / b for a, b in zip(left, right, strict=True))
    strict, late_2019, year_2020, year_2021 = (
        end / start for start, end in zip(ratios, ratios[1:])
    )
    late = late_2019 * year_2020 * year_2021
    total = strict * late
    without = strict * late_2019 * year_2021
    needed = threshold / without
    return {
        "status": "OK",
        "strict_log_bp": _text(_log_bp(strict)),
        "late_log_bp": _text(_log_bp(late)),
        "late_2019_log_bp": _text(_log_bp(late_2019)),
        "log_2020_bp": _text(_log_bp(year_2020)),
        "log_2021_bp": _text(_log_bp(year_2021)),
        "total_log_bp": _text(_log_bp(total)),
        "without_2020_log_bp": _text(_log_bp(without)),
        "total_sign": _direction(total),
        "without_2020_sign": _direction(without),
        "fraction_2020_pct": _text(_excess_pct(year_2020)),
        "required_2020_log_bp": _text(_log_bp(needed)),
        "required_2020_pct": _text(_excess_pct(needed)),
        "gap_2020_pp": _text(_excess_pct(year_2020) - _excess_pct(needed)),
        "growth_target_met": total >= threshold,
    }


def _bridge(strict, flat):
    anchors, unavailable = {}, {}
    for name in feed.BOOKS:
        left = strict.get("books", {}).get(name, strict)
        right = flat.get("books", {}).get(name, flat)
        status = _severity((left["status"], right["status"]))
        if status != "OK":
            unavailable[name] = status
            continue
        try:
            anchors[name] = _anchors(strict, flat, name)
        except KeyError:
            unavailable[name] = "UNKNOWN"
        except (ValueError, ArithmeticError, TypeError):
            unavailable[name] = "STOP"

    years = sum(ENDPOINT_MONTHS) // 12
    threshold = ANNUAL_FACTOR ** years
    pairs = {}
    with localcontext() as ctx:
        ctx.prec = 60
        for pair in feed.PAIRS:
            left, right = pair.split("-")
            if left in anchors and right in anchors:
                pairs[pair] = _bridge_pair(anchors[left], anchors[right], threshold)
            else:
                status = _severity((unavailable.get(left, "OK"), unavailable.get(right, "OK")))
                pairs[pair] = _problem(status, "нет согласованных опорных оценок двух книг")
        return {
            "status": _severity([row["status"] for row in pairs.values()]),
            "months": sum(ENDPOINT_MONTHS),
            "segment_months": list(ENDPOINT_MONTHS),
            "threshold_total_log_bp": _text(_log_bp(threshold)),
            "pairs": pairs,
        }


def _readable(value):
    return f"{Decimal(value):,.2f}".replace(",", " ").replace(".", ",")


def _panel(bridge):
    primary = bridge["pairs"]["B-M"]
    if primary["status"] == "OK":
        actual = _readable(primary["fraction_2020_pct"])
        required = _readable(primary["required_2020_pct"])
        answer = f"B-M в 2020 дал {actual}% относительного роста. Для 0,5% годовых за весь FLAT требовалось {required}%"
    else:
        answer = f'Вклад 2020 в итог B-M - {primary["status"]}'
    fields = ("strict_log_bp", "late_log_bp", "log_2020_bp", "total_log_bp", "required_2020_pct")
    rows = []
    for pair, row in bridge["pairs"].items():
        cells = [_readable(row[key]) if row["status"] == "OK" else row["status"] for key in fields]
        rows.append([pair, *cells])
    return {
        "title": "Как вклад 2020 года меняет итог за 25 лет",
        "answer": answer,
        "columns": [
            "Пара", "Первые 270 мес., лог. б.п.", "Следующие 30 мес., лог. б.п.",
            "Вклад 2020, лог. б.п.", "Итог FLAT, лог. б.п.", "Нужный рост в 2020, %",
        ],
        "rows": rows,
        "note": (
            "Числа относятся к отношению капиталов левой и правой книги. "
            "Порог 0,5% годовых за 300 месяцев рассчитан при фиксированных вкладах остальных месяцев. "
            "FLAT содержит условное продолжение"
        ),
    }


def _summary(bridge):
    fields = ("status", "fraction_2020_pct", "required_2020_pct", "total_sign", "without_2020_sign", "reason")
    return {
        "status": bridge["status"],
        "pairs": {
            pair: {key: bridge["pairs"][pair][key] for key in fields if key in bridge["pairs"][pair]}
            for pair in FOCUS
        },
        "note": "Слагаемые описывают сохраненный путь на долях с условным продолжением FLAT",
    }


def study():
    inputs = feed.cases()
    feed.require(
        len(inputs) == len(feed.SPECS) and {c["id"] for c in inputs} == feed.SPECS.keys(),
        "набор сроков",
    )
    reference = feed.reference()
    cases = {c["id"]: account(c, reference) for c in inputs}
    bridge = _bridge(cases["STRICT"], cases["FLAT"])
    return {"cases": cases, "bridge": bridge, "summary": _summary(bridge), "panel": _panel(bridge)}
