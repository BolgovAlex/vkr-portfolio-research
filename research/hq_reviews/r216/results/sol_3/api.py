"""Разность денежных статей и касание при общей переоценке бумаг"""

from decimal import Context, Decimal, localcontext
from fractions import Fraction
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r216 import feed


COMPONENTS = ("cash", "pending", "rights", "equity")
ZERO, ONE = Fraction(0), Fraction(1)
BP = 10000
STRESS = Fraction(1, 100)


def _usd(value):
    return None if value is None else Fraction(value) / feed.USD


def _sign(value):
    if value is None:
        return "UNKNOWN"
    return "POSITIVE" if value > 0 else "NEGATIVE" if value < 0 else "ZERO"


def _range(low, high):
    return {"low": low, "high": high}


def _book(raw):
    amounts = {key: raw.get(key) for key in ("nav", *COMPONENTS)}
    feed.require(all(value is None or type(value) is int and value >= 0 for value in amounts.values()),
                 "денежные статьи")
    nav = amounts["nav"]
    if None not in amounts.values():
        feed.require(sum(amounts[key] for key in COMPONENTS) == nav, "денежный баланс")

    reason = None
    if None in amounts.values():
        reason = "не хватает денежной статьи"
    elif nav == 0:
        reason = "доли при нулевом капитале неизвестны"
    return {
        "status": "UNKNOWN" if reason else "OK",
        "reason": reason,
        **{key + "_usd": _usd(value) for key, value in amounts.items()},
        **{key + "_share": Fraction(amounts[key], nav) if nav and amounts[key] is not None else None
           for key in COMPONENTS},
    }


def _price_ready(c, left, right):
    prices = c.get("prices")
    shares = (left.get("shares"), right.get("shares"))
    if prices is None or None in shares or None in prices.values():
        return False

    for positions in shares:
        feed.require(all(type(qty) is int and qty > 0 for qty in positions.values()), "количества бумаг")
        if not positions.keys() <= prices.keys():
            return False
    feed.require(all(type(price) is int and price > 0 for price in prices.values()), "цены акций")
    return True


def _targets(c, pair):
    if c["id"] == feed.FINAL:
        year = (c.get("history") or {}).get("2020") or {}
        books = year.get("books") or {}
        sides = [(books.get(book) or {}) for book in pair.split("-")]
        values = [row.get(key) for row in sides for key in ("open", "close")]
        if any(value in (None, "") for value in (*values, year.get("start"), year.get("end"))):
            return {"ORDER": ONE, "SCALE": Fraction(201, 200), "YEAR": None}
        feed.require(all(Fraction(value) > 0 for value in values), "годовые оценки капитала")
    return feed.targets(c, pair)


def _allowed_shares(base, rights, limit):
    if rights == 0:
        return (ZERO, ONE) if abs(base) <= limit else None
    a, b = sorted(((-limit - base) / rights, (limit - base) / rights))
    low, high = max(ZERO, a), min(ONE, b)
    return (low, high) if low <= high else None


def _radius(gap, norm):
    if gap == 0:
        return ZERO
    return abs(gap) * BP / norm if norm and abs(gap) <= norm else None


def _rights_valuation(base, rights, norm):
    full = base + rights
    zero = _allowed_shares(base, rights, ZERO)
    result = {
        "gap_at_zero_usd": base,
        "gap_range_usd": _range(min(base, full), max(base, full)),
        "zero_gap_shares": _range(*zero) if zero is not None else None,
        "strict_switch_without_prices": base * full < 0,
        "min_rho_bp": None,
        "max_rho_bp": None,
        "min_at_share": None,
        "max_at_share": None,
        "feasible_shares": None,
        "all_shares_reachable": None,
    }
    if norm is None:
        return {**result, "status": "UNKNOWN", "reason": "не хватает позиций или цен"}

    feasible = _allowed_shares(base, rights, norm)
    if feasible is None:
        reason = "нулевая чувствительность к ценам" if norm == 0 else "касание вне допустимого радиуса 100%"
        return {**result, "status": "NONE", "reason": reason, "all_shares_reachable": False}

    def abs_gap(share):
        return abs(base + rights * share)

    at_min = zero[0] if zero is not None else min(feasible, key=abs_gap)
    at_max = max(feasible, key=abs_gap)
    return {
        **result,
        "status": "OK",
        "reason": None,
        "min_rho_bp": _radius(abs_gap(at_min), norm),
        "max_rho_bp": _radius(abs_gap(at_max), norm),
        "min_at_share": at_min,
        "max_at_share": at_max,
        "feasible_shares": _range(*feasible),
        "all_shares_reachable": feasible == (ZERO, ONE),
    }


def _stress_band(low, high):
    signs = []
    if low < 0:
        signs.append("NEGATIVE")
    if low <= 0 <= high:
        signs.append("ZERO")
    if high > 0:
        signs.append("POSITIVE")
    return {
        "gap_range_usd": _range(low, high),
        "signs": signs,
        "min_shortfall_usd": max(ZERO, low, -high),
        "min_shortfall_to_target_usd": max(ZERO, -high),
    }


def _stress_1pct(base, rights, norm):
    width = STRESS * norm
    full = base + rights
    face = _stress_band(full - width, full + width)
    valuation = _stress_band(min(base, full) - width, max(base, full) + width)
    shares = _allowed_shares(base, rights, width)
    distance = face["min_shortfall_usd"]
    nearest_change = -distance if full > 0 else distance
    return {
        "at_face": face,
        "over_rights": valuation,
        "rights_contribution_available_usd": _range(min(ZERO, rights), max(ZERO, rights)),
        "rights_contribution_for_touch_usd": _range(-base - width, -base + width),
        "closest_change_from_face_for_touch_usd": nearest_change,
        "rights_share_for_touch": _range(*shares) if shares is not None else None,
        "rights_change_touch_result": (shares != (ZERO, ONE)) if abs(full) <= width else (shares is not None),
    }


def _target(c, pair, q, books, can_price):
    left, right = (books[k] for k in pair.split("-"))
    fields = ("nav", *COMPONENTS)
    differences = {}
    for key in fields:
        a, b = left[key + "_usd"], right[key + "_usd"]
        differences[key + "_usd"] = a - q * b if None not in (q, a, b) else None

    gap = differences.pop("nav_usd")
    cash = differences["cash_usd"]
    result = {
        "q": q,
        "gap_usd": gap,
        **differences,
        "norm_usd": None,
        "rho_bp": None,
        "rights_valuation": None,
        "stress_1pct": None,
        "nav_sign": _sign(gap),
        "cash_only_sign": _sign(cash),
        "cash_only_changes_sign": None if None in (cash, gap) else _sign(cash) != _sign(gap),
        "value_preserving_transfer_gap_usd": gap,
        "value_preserving_transfer_changes_sign": None if gap is None else False,
    }
    if None in (gap, *differences.values()):
        return {**result, "status": "UNKNOWN", "reason": "не хватает денежных статей или ориентира"}

    feed.require(sum(differences.values()) == gap, "разность денежных статей")
    rights = differences["rights_usd"]
    base = gap - rights
    if not can_price:
        return {**result, "status": "UNKNOWN", "reason": "не хватает позиций или цен",
                "rights_valuation": _rights_valuation(base, rights, None)}

    raw_gap, changes = feed.linear(c, pair, q)
    feed.require(_usd(raw_gap) == gap and _usd(sum(changes.values())) == differences["equity_usd"],
                 "согласованность позиций и оценок")
    norm = _usd(sum(map(abs, changes.values())))
    rho = _radius(gap, norm)
    reason = None
    if rho is None:
        reason = "нулевая чувствительность к ценам" if norm == 0 else "касание вне допустимого радиуса 100%"
    return {
        **result,
        "status": "OK" if rho is not None else "NONE",
        "reason": reason,
        "norm_usd": norm,
        "rho_bp": rho,
        "rights_valuation": _rights_valuation(base, rights, norm),
        "stress_1pct": _stress_1pct(base, rights, norm),
    }


def _json(value):
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {key: _json(child) for key, child in value.items()}
    return value


def balances(c):
    """Раскладывает сравнения на снимке и варьирует единую долю оценки прав"""
    raw = c.get("books") or {}
    books = {name: _book(raw.get(name) or {}) for name in feed.BOOKS}
    pairs = {}
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        can_price = _price_ready(c, raw.get(left) or {}, raw.get(right) or {})
        pairs[pair] = {"targets": {key: _target(c, pair, q, books, can_price)
                                   for key, q in _targets(c, pair).items()}}
    complete = all(book["status"] == "OK" for book in books.values()) and all(
        target["status"] != "UNKNOWN" for pair in pairs.values() for target in pair["targets"].values()
    )
    return _json({
        "status": "OK" if complete else "UNKNOWN",
        "reason": None if complete else "часть оценок или ориентиров неизвестна",
        "phase": c.get("phase"),
        "books": books,
        "pairs": pairs,
    })


def _display(value, places=2):
    if value is None:
        return "UNKNOWN"
    number = Fraction(value)
    with localcontext(Context(prec=65)):
        normal = Decimal(number.numerator) / Decimal(number.denominator)
        return format(normal, f",.{places}f").translate(str.maketrans(".,", ", "))


def _panel(final):
    rows = []
    closest = []
    for pair, row in final["pairs"].items():
        for key, target in row["targets"].items():
            valuation = target["rights_valuation"] or {}
            lo, hi = valuation.get("min_rho_bp"), valuation.get("max_rho_bp")
            if lo is None:
                radius = "Вне 100%" if valuation.get("status") == "NONE" else "UNKNOWN"
            else:
                radius = _display(lo) if lo == hi else f"от {_display(lo)} до {_display(hi)}"
            stress = target["stress_1pct"]
            shortfall = stress["over_rights"]["min_shortfall_usd"] if stress is not None else None
            if shortfall is not None:
                closest.append((Fraction(shortfall), pair, key))
            rows.append([f"{pair} / {key}", _display(target["gap_usd"]), _display(target["cash_usd"]),
                         _display(target["rights_usd"]), radius, _display(shortfall)])
    if len(closest) == len(rows) and closest:
        shortfall, pair, key = min(closest)
        answer = (f"На 30.12.2020 при 1% к касанию ближе всего {pair} по {key}, "
                  f"минимальная нехватка {_display(shortfall)} USD")
    else:
        answer = "Разность капитала и кассы на 30.12.2020 при переоценке цен и прав"
    return {
        "title": "Сколько не хватает до касания при переоценке",
        "answer": answer,
        "columns": ["Пара / ориентир", "Разрыв капитала, USD", "Разрыв кассы, USD", "Вклад прав, USD",
                    "Радиус при оценке прав, б.п.", "До касания при 1%, USD"],
        "rows": rows,
        "note": ("Левая книга минус правая с множителем ориентира. Радиус и нехватка учитывают общую долю оценки "
                 "прав от 0 до 100%, незавершенные продажи оценены по ведомости. Это сценарный снимок R67"),
    }


def study():
    records = feed.cases()
    cases = {c["id"]: balances(c) for c in records}
    feed.require(len(cases) == len(records) == 13 and list(cases)[-1] == feed.FINAL, "даты снимков")
    final = cases[feed.FINAL]
    targets = [target for case in cases.values() for pair in case["pairs"].values()
               for target in pair["targets"].values()]
    rights_switches = sum((target["rights_valuation"] or {}).get("strict_switch_without_prices") is True
                          for target in targets)
    cash_differences = sum(target["cash_only_changes_sign"] is True for target in targets)
    final_pairs = {
        pair: {
            key: {
                "gap_usd": target["gap_usd"],
                "min_shortfall_1pct_usd": (target["stress_1pct"]["over_rights"]["min_shortfall_usd"]
                                           if target["stress_1pct"] is not None else None),
            }
            for key, target in row["targets"].items()
        }
        for pair, row in final["pairs"].items()
    }
    return {
        "cases": cases,
        "summary": {
            "status": "OK" if all(case["status"] == "OK" for case in cases.values()) else "UNKNOWN",
            "final_date": feed.FINAL,
            "final_pairs": final_pairs,
            "tested_targets": len(targets),
            "strict_rights_switches": rights_switches,
            "cash_only_sign_differences": cash_differences,
        },
        "panel": _panel(final),
    }
