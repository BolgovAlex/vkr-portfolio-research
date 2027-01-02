"""Эквивалентные издержки сторон и архивные границы капиталов"""

from dataclasses import dataclass
from decimal import Decimal as D, DecimalException, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r212 import feed


CENT = D("0.01")
REFERENCE_USD = D(100000)
SIDES = ("left", "right")


@dataclass(frozen=True)
class _Scenario:
    nav: D
    buy: D
    sell: D


def _text(value):
    if value is None:
        return None
    integer, _, decimals = format(value.copy_abs() if not value else value, "f").partition(".")
    return f"{integer}.{decimals.ljust(9, '0')}"


def _interval(pair):
    return {"low": _text(pair[0]), "high": _text(pair[1])}


def _effective(fee, slip):
    return fee + (1 + fee) * slip, fee + (1 - fee) * slip


def _archive(account):
    scenarios = {}
    for key, row in (account.get("archive") or {}).items():
        if any(row.get(name) in (None, "") for name in ("fee_bp", "slip_bp", "nav")):
            continue
        f, s, nav = (D(row[k]) for k in ("fee_bp", "slip_bp", "nav"))
        feed.require(all(value.is_finite() for value in (f, s, nav)), "ARCHIVE_NONFINITE")
        if key == "FREE":
            feed.require(f == s == 0, "FREE_COST")
        else:
            feed.require(f == feed.G * feed.BP and key == str(int(s)) and s == int(s)
                         and 0 <= s < feed.BP, "ARCHIVE_RATE")
        feed.require(nav > 0, "ARCHIVE_NAV")
        buy, sell = _effective(f / feed.BP, s / feed.BP)
        scenarios[key] = _Scenario(nav, buy, sell)
    sequence = sorted(scenarios.values(), key=lambda item: item.buy)
    feed.require(all(a.nav >= b.nav for a, b in zip(sequence, sequence[1:])),
                 "ARCHIVE_MONOTONICITY")
    return scenarios


def _neighbors(archives, fee):
    left, right = archives["left"], archives["right"]
    shared = left.keys() & right.keys()
    cheaper, dearer = [], []
    for key in shared:
        s = left[key]
        if max(s.buy, s.sell) <= fee:
            cheaper.append(key)
        if min(s.buy, s.sell) >= fee:
            dearer.append(key)
    return (
        max(cheaper, key=lambda key: left[key].buy, default=None),
        min(dearer, key=lambda key: left[key].buy, default=None),
    )


def _band(account, rate):
    record = (account.get("bands") or {}).get(str(rate)) or {}
    lo, hi = (D(record[k]) if record.get(k) not in (None, "") else None for k in ("nav_lo", "nav_hi"))
    feed.require(all(p is None or (p.is_finite() and p > 0) for p in (lo, hi)), "BAND_NAV")
    feed.require(lo is None or hi is None or lo <= hi, "BAND_ORDER")
    return lo, hi


def _width(pair):
    lo, hi = pair
    return hi - lo if lo is not None and hi is not None else None


def _difference(left, right):
    lo = left[0] - right[1] if left[0] is not None and right[1] is not None else None
    hi = left[1] - right[0] if left[1] is not None and right[0] is not None else None
    return lo, hi


def _sign(pair):
    lo, hi = pair
    if lo is not None and lo > 0:
        return "POSITIVE"
    if hi is not None and hi < 0:
        return "NEGATIVE"
    return "UNKNOWN"


def _intersection(archive, band):
    lo = max((x for x in (archive[0], band[0]) if x is not None), default=None)
    hi = min((x for x in (archive[1], band[1]) if x is not None), default=None)
    feed.require(lo is None or hi is None or lo <= hi, "EMPTY_INTERSECTION")
    return lo, hi


def _cost_example(fee, slip):
    buy, sell = _effective(feed.G, slip)
    return {
        "slip_bp": _text(slip * feed.BP),
        "buy_cost_usd": _text(REFERENCE_USD * buy),
        "sell_cost_usd": _text(REFERENCE_USD * sell),
        "buy_error_usd": _text(REFERENCE_USD * (buy - fee)),
        "sell_error_usd": _text(REFERENCE_USD * (sell - fee)),
    }


def _equivalence(fee):
    if fee < feed.G:
        return {
            "buy_equal_bp": "UNKNOWN", "sell_equal_bp": "UNKNOWN",
            "equal_shift_status": "UNKNOWN", "equal_shift_reason": "BELOW_BASE_FEE",
            "single_shift_matches": False, "per_100k_usd": None,
        }
    gap = fee - feed.G
    buy, sell = gap / (1 + feed.G), gap / (1 - feed.G)
    return {
        "buy_equal_bp": _text(buy * feed.BP), "sell_equal_bp": _text(sell * feed.BP),
        "equal_shift_status": "PASS", "single_shift_matches": buy == sell,
        "per_100k_usd": {
            "target_cost_usd": _text(REFERENCE_USD * fee),
            "buy_equal": _cost_example(fee, buy), "sell_equal": _cost_example(fee, sell),
            "additive": _cost_example(fee, gap),
        },
    }


def _level(c, archives, rate):
    fee = D(rate) / feed.BP
    cheaper, dearer = _neighbors(archives, fee)
    nav = {
        side: (archives[side][dearer].nav if dearer is not None else None,
               archives[side][cheaper].nav if cheaper is not None else None)
        for side in SIDES
    }
    bands = {side: _band(c[side], rate) for side in SIDES}
    intersection = {side: _intersection(nav[side], bands[side]) for side in SIDES}
    widths = {
        side: {"archive": _text(_width(nav[side])), "band": _text(_width(bands[side]))}
        for side in SIDES
    }
    diff_nav = _difference(nav["left"], nav["right"])
    diff_band = _difference(bands["left"], bands["right"])
    diff_intersection = _difference(intersection["left"], intersection["right"])
    reasons = []
    if cheaper is None or dearer is None:
        reasons.append("MISSING_ARCHIVE_SIDE")
    if any(None in bands[side] for side in SIDES):
        reasons.append("MISSING_BAND_SIDE")
    return {
        "status": "UNKNOWN" if reasons else "PASS",
        "reasons": reasons,
        **_equivalence(fee),
        "cheaper": cheaper, "dearer": dearer,
        "left_nav": _interval(nav["left"]), "right_nav": _interval(nav["right"]),
        "left_band": _interval(bands["left"]), "right_band": _interval(bands["right"]),
        "widths_usd": widths,
        "archive_delta_usd": _interval(diff_nav), "band_delta_usd": _interval(diff_band),
        "intersection_delta_usd": _interval(diff_intersection),
        "archive_sign": _sign(diff_nav), "band_sign": _sign(diff_band),
    }


def _failure_level(status, reason, rate):
    empty = _interval((None, None))
    return {
        "status": status, "reasons": [reason], **_equivalence(D(rate) / feed.BP),
        "cheaper": None, "dearer": None, "left_nav": empty.copy(), "right_nav": empty.copy(),
        "archive_delta_usd": empty.copy(), "band_delta_usd": empty.copy(),
        "archive_sign": "UNKNOWN", "band_sign": "UNKNOWN",
    }


def _failure_case(status, reason):
    return {
        "status": status,
        "levels": {str(rate): _failure_level(status, reason, rate) for rate in feed.RATES},
    }


def _reason(exc):
    message = str(exc)
    return message[5:] if message.startswith("STOP ") else "INCONSISTENT_NUMBER"


def execution(c):
    """Ограничить капитал соседними сценариями без нового счета"""
    with localcontext(prec=65):
        try:
            archives = {side: _archive(c[side]) for side in SIDES}
        except KeyError:
            return _failure_case("UNKNOWN", "MISSING_BOOK")
        except (ValueError, DecimalException) as exc:
            return _failure_case("STOP", _reason(exc))

        levels = {}
        for rate in feed.RATES:
            try:
                levels[str(rate)] = _level(c, archives, rate)
            except (ValueError, DecimalException) as exc:
                levels[str(rate)] = _failure_level("STOP", _reason(exc), rate)
        statuses = {row["status"] for row in levels.values()}
        status = "STOP" if "STOP" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "PASS"
        return {"status": status, "levels": levels}


def _display(value, rounding):
    if value is None:
        return "UNKNOWN"
    amount = D(value).quantize(CENT, rounding=rounding)
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",")


def _range(interval):
    lo = _display(interval["low"], ROUND_FLOOR)
    hi = _display(interval["high"], ROUND_CEILING)
    return f"{lo} до {hi}"


def _panel(cases):
    rows = []
    for period in feed.PERIODS:
        for pair in feed.PAIRS:
            level = cases[f"{period}/{pair}"]["levels"]["10"]
            cheaper, dearer = level["cheaper"], level["dearer"]
            anchors = f"{cheaper} / {dearer}" if cheaper is not None and dearer is not None else "UNKNOWN"
            rows.append([
                f"{period} / {pair}", anchors, _range(level["left_nav"]), _range(level["right_nav"]),
                _range(level["archive_delta_usd"]), _range(level["band_delta_usd"]),
            ])
    main = cases["STRICT/H-M"]["levels"]["10"]
    answer = (
        "В STRICT при 10 б.п. архив оставляет знак H-M неизвестным. "
        f"Аналитическая разность составляет от {_range(main['band_delta_usd'])} USD"
        if main["status"] == "PASS" and main["archive_sign"] == "UNKNOWN" and main["band_sign"] == "POSITIVE"
        else "Диапазоны при комиссии 10 б.п. на сторону для двух окон"
    )
    return {
        "title": "Как опубликованные сценарии ограничивают капитал при тарифе 10 б.п.",
        "answer": answer,
        "columns": [
            "Окно и пара", "Сдвиг дешевле / дороже, б.п.", "Левая книга, USD",
            "Правая книга, USD", "Разность по архиву, USD", "Разность по обороту, USD",
        ],
        "rows": rows,
        "note": "Сдвиг задан от исходной цены. Комиссия 3 б.п. начисляется на смещенный номинал. "
                "Границы округлены наружу. FLAT содержит условное продолжение",
    }


def study():
    ids = tuple(f"{period}/{pair}" for period in feed.PERIODS for pair in feed.PAIRS)
    try:
        rows = feed.cases()
    except FileNotFoundError:
        rows = []
    cases = {c["id"]: execution(c) for c in rows}
    feed.require(len(cases) == len(rows) and cases.keys() <= set(ids), "CASES")
    for key in ids:
        if key not in cases:
            cases[key] = _failure_case("UNKNOWN", "MISSING_CASE")
    statuses = {c["status"] for c in cases.values()}
    status = "STOP" if "STOP" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "PASS"
    return {
        "cases": cases,
        "summary": {
            "status": status,
            "fee_bp_for_panel": 10,
            "by_case": {
                key: {"status": c["status"], "archive_sign": c["levels"]["10"]["archive_sign"],
                      "band_sign": c["levels"]["10"]["band_sign"]}
                for key, c in cases.items()
            },
        },
        "panel": _panel(cases),
    }
