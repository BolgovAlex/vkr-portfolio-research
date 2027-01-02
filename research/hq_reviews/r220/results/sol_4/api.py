"""Границы издержек на долях и отдельный 2020 год в целых акциях"""

from decimal import Decimal as D, InvalidOperation, localcontext
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r220 import feed


BOOKS = ("H", "B", "M")
FRACTION_DATES = ("2019-12-31", "2020-12-31")
WHOLE_DATES = ("2019-12-31", "2020-12-30")
GRID = (0, 1, 5, 10, 25, 50, 100, 250, 500)
BUFFERS = (0, 50)
MICRO_USD = D(1_000_000)
BUFFER_BASIS_USD = D(100_000)
BOUNDARY = (
    "Пути разработки R215 и R67. Гарантия только на сетке R210 "
    "при сохраненных количествах, исходных лимитах и отдельном кассовом запасе"
)


def _number(value):
    if value is None or value == "" or value == "UNKNOWN":
        raise KeyError("NUMBER")
    number = D(value)
    if not number.is_finite():
        raise ValueError("NUMBER")
    return number


def _text(number):
    return format(number, "f") if number.as_tuple().exponent < -8 else f"{number:.8f}"


def _pct(number):
    return f"{number:.12f}"


def _sign(number):
    return int(number > 0) - int(number < 0)


def _failed(status, reason):
    return {"status": status, "reason": reason}


def _witness(item, base_sign, common):
    status = item["status"]
    if status in ("NONE", "UNKNOWN"):
        return {"status": status, "witness": None, "sign": None, "difference_usd": None}
    if status != "OK":
        raise ValueError("SLIP_STATUS")
    left = _number(item["witness"]["left_slip_bp"])
    right = _number(item["witness"]["right_slip_bp"])
    difference = _number(item["difference_usd"])
    sign = _sign(difference)
    if min(left, right) < 0 or (common and left != right) or sign == base_sign:
        raise ValueError("SLIP_WITNESS")
    return {
        "status": "OK",
        "witness": {
            "left_slip_bp": int(left) if left == int(left) else format(left, "f"),
            "right_slip_bp": int(right) if right == int(right) else format(right, "f"),
        },
        "sign": sign,
        "difference_usd": _text(difference),
    }


def execution(c):
    if c is None:
        return _failed("UNKNOWN", "MISSING_PATH")
    try:
        name, months = c["id"], c["months"]
        if name not in feed.SPECS or months != feed.SPECS[name][1] or c["fee_bp"] != 3:
            return _failed("STOP", "PATH_CONFLICT")
        pairs = {}
        for pair in feed.PAIRS:
            row = c["pairs"][pair]
            delta = _number(row["delta_usd"])
            sign = _sign(delta)
            pairs[pair] = {
                "base_sign": sign,
                "base_delta_usd": _text(delta),
                "common": _witness(row["slip"]["common"], sign, common=True),
                "independent": _witness(row["slip"]["independent"], sign, common=False),
            }
        return {"status": "OK", "months": months, "pairs": pairs}
    except KeyError:
        return _failed("UNKNOWN", "MISSING_PATH_FIELD")
    except (ValueError, TypeError, InvalidOperation):
        return _failed("STOP", "PATH_CONFLICT")


def _at_date(points, date):
    found = [point for point in points if point["date"] == date]
    if not found:
        raise KeyError("YEAR_DATE")
    if len(found) != 1:
        raise ValueError("YEAR_DATE")
    return _number(found[0]["nav_usd"])


def _growth(numerator, denominator):
    if numerator <= 0 or denominator <= 0:
        raise ValueError("CAPITAL")
    difference = numerator - denominator
    return D(100) * difference / denominator, _sign(difference)


def _relative_growth(left, right):
    left_open, left_close = left
    right_open, right_close = right
    return _growth(left_close * right_open, left_open * right_close)


def _indexed(rows, identify):
    result = {}
    for row in rows:
        key = identify(row)
        if key in result:
            raise ValueError("DUPLICATE_ROW")
        result[key] = row
    return result


def _budget_10(ref):
    rows = [row for row in ref["budget"] if _number(row["bp"]) == 10]
    return _indexed(rows, lambda row: row["book"])


def _book_output(fraction, whole, account, budget):
    ex = account["execution"]["all"]
    counts = {key: int(ex[key]) for key in ("submitted", "filled", "rejected")}
    if min(counts.values()) < 0 or counts["submitted"] != counts["filled"] + counts["rejected"]:
        raise ValueError("ORDER_COUNTS")

    required = _number(budget["required"]) / MICRO_USD
    slack = _number(budget["min_slack"]) / MICRO_USD
    short = int(budget["short"])
    signals = int(budget["signals"])
    if required != max(D(0), -slack) or not 0 <= short <= signals or (short > 0) != (required > 0):
        raise ValueError("BUDGET_10")
    return {
        "fraction_open_usd": _text(fraction[0]),
        "fraction_close_usd": _text(fraction[1]),
        "fraction_2020_pct": _pct(_growth(fraction[1], fraction[0])[0]),
        "whole_open_usd": _text(whole[0]),
        "whole_close_usd": _text(whole[1]),
        "whole_2020_pct": _pct(_growth(whole[1], whole[0])[0]),
        **counts,
        "fee_usd": _text(_number(ex["fee_usd"])),
        "budget_10": {
            "signals": signals,
            "short_signals": short,
            "required_usd": _text(required),
            "min_slack_usd": _text(slack),
        },
    }


def _flag(value):
    if value not in ("True", "False"):
        raise ValueError("STRESS_FLAG")
    return value == "True"


def _confirmed_prefix(levels):
    last = None
    for bp, both in levels:
        if not both:
            break
        last = bp
    return {"status": "OK" if last is not None else "NONE", "max_bp": last}


def _stress_state(row, base, buffer_bp):
    delta, low, high, required = (
        _number(row[key]) / MICRO_USD for key in ("delta", "low", "high", "required")
    )
    sign, funded, both = (_flag(row[key]) for key in ("sign", "funded", "both"))
    preserved = _sign(low) == _sign(high) == _sign(base)
    enough = required <= BUFFER_BASIS_USD * buffer_bp / 10_000
    if (
        delta != base or not low <= base <= high or required < 0
        or sign != preserved or funded != enough or both != (sign and funded)
    ):
        raise ValueError("STRESS_CONFLICT")
    return {"low": low, "high": high, "required": required, "sign": sign, "funded": funded, "both": both}


def _stress_pair(index, pair, base, required_10):
    prefixes = {}
    at_10 = {}
    for buffer in BUFFERS:
        states = {bp: _stress_state(index[pair, buffer, bp], base, buffer) for bp in GRID}
        prefixes[str(buffer)] = _confirmed_prefix((bp, state["both"]) for bp, state in states.items())
        at_10[buffer] = states[10]

    plain, reserved = at_10[0], at_10[50]
    if plain["required"] != required_10 or any(
        plain[key] != reserved[key] for key in ("low", "high", "required", "sign")
    ):
        raise ValueError("PAIR_BUDGET_10")
    return prefixes, {
        "low_usd": _text(plain["low"]),
        "high_usd": _text(plain["high"]),
        "required_per_book_usd": _text(plain["required"]),
        "sign_preserved": plain["sign"],
        "funded_without_buffer": plain["funded"],
        "funded_with_50_bp": reserved["funded"],
    }


def _year_pair(pair, fraction, whole, books, year, stress):
    left, right = pair.split("-")
    fraction_rate, fraction_sign = _relative_growth(fraction[left], fraction[right])
    whole_rate, whole_sign = _relative_growth(whole[left], whole[right])
    close_left, close_right = fraction[left][1], fraction[right][1]
    close_only, close_sign = _growth(close_left, close_right)

    row = year["pairs"][pair]
    amount = _number(row["change_usd"])
    left_open, left_close = whole[left]
    right_open, right_close = whole[right]
    pieces = {key: _number(row["usd"][key]) for key in ("price", "earned", "fee", "unexplained")}
    if amount != (left_close - left_open) - (right_close - right_open) or sum(pieces.values()) != amount:
        raise ValueError("WHOLE_RECONCILIATION")
    if pieces["fee"] != _number(books[right]["fee_usd"]) - _number(books[left]["fee_usd"]):
        raise ValueError("WHOLE_FEE")

    required_10 = max(_number(books[book]["budget_10"]["required_usd"]) for book in (left, right))
    prefixes, stress_10 = _stress_pair(stress, pair, amount, required_10)
    return {
        "fraction_2020_pct": _pct(fraction_rate),
        "whole_2020_pct": _pct(whole_rate),
        "fraction_sign": fraction_sign,
        "whole_sign": whole_sign,
        "fraction_close_delta_usd": _text(close_left - close_right),
        "fraction_close_only_pct": _pct(close_only),
        "fraction_close_only_sign": close_sign,
        "whole_change_usd": _text(amount),
        "whole_components_usd": {f"{key}_usd": _text(value) for key, value in pieces.items()},
        "stress_prefix": prefixes,
        "stress_10": stress_10,
    }


def _bridge(flat, ref):
    year = ref["year"]
    if (
        flat["id"] != "FLAT" or flat["months"] != feed.SPECS["FLAT"][1] or flat["fee_bp"] != 3
        or (year["start"], year["end"]) != WHOLE_DATES or year["phase"] != "PLAN_CLOSE_3"
    ):
        raise ValueError("YEAR_SCOPE")
    budget = _budget_10(ref)
    fraction, whole, books = {}, {}, {}
    for book in BOOKS:
        fraction[book] = tuple(_at_date(flat["books"][book]["points"], date) for date in FRACTION_DATES)
        account = year["books"][book]
        opening = account["account"]["opening"]
        closing = account["account"]["closing"]
        if (opening["date"], closing["date"]) != WHOLE_DATES or closing["phase"] != year["phase"]:
            raise ValueError("ACCOUNT_DATES")
        whole[book] = tuple(_number(point["nav_usd"]) for point in (opening, closing))
        if whole[book][0] != BUFFER_BASIS_USD:
            raise ValueError("WHOLE_OPENING")
        books[book] = _book_output(fraction[book], whole[book], account, budget[book])

    stress_rows = [row for row in ref["stress"] if _number(row["buffer_bp"]) in BUFFERS]
    stress = _indexed(
        stress_rows,
        lambda row: (row["pair"], _number(row["buffer_bp"]), _number(row["bp"])),
    )
    return {
        "status": "OK",
        "fraction_period": {"start": FRACTION_DATES[0], "end": FRACTION_DATES[1], "path": "FLAT"},
        "whole_period": {
            "start": WHOLE_DATES[0], "end": WHOLE_DATES[1], "phase": year["phase"],
            "scenario_since": "2020-06-12", "fee_bp": 3,
        },
        "stress_grid_bp": list(GRID),
        "stress_buffer_basis_usd": _text(BUFFER_BASIS_USD),
        "pairs": {
            pair: _year_pair(pair, fraction, whole, books, year, stress)
            for pair in feed.WHOLE
        },
        "books": books,
    }


def _bridge_result(flat):
    failure = None
    if flat is None:
        failure = _failed("UNKNOWN", "MISSING_FLAT")
    else:
        try:
            with localcontext() as ctx:
                ctx.prec = 60
                return _bridge(flat, feed.reference())
        except (KeyError, OSError):
            failure = _failed("UNKNOWN", "MISSING_REFERENCE")
        except (ValueError, TypeError, InvalidOperation):
            failure = _failed("STOP", "BRIDGE_CONFLICT")
    return {**failure, "pairs": {}, "books": {}}


def _panel(bridge):
    title = "2020 год: рост и денежная обеспеченность"
    if bridge["status"] != "OK":
        return {
            "title": title,
            "answer": bridge["status"],
            "columns": ["Пара", "Статус"],
            "rows": [[pair, bridge["status"]] for pair in feed.WHOLE],
            "note": BOUNDARY,
        }
    rows = []
    for pair, row in bridge["pairs"].items():
        at_10 = row["stress_10"]
        shortage = D(at_10["required_per_book_usd"])
        funded = "Хватает" if at_10["funded_without_buffer"] else f"Нехватка {shortage:.2f} USD".replace(".", ",")
        limits = [
            str(item["max_bp"]) if item["status"] == "OK" else item["status"]
            for item in (row["stress_prefix"]["0"], row["stress_prefix"]["50"])
        ]
        rows.append([
            pair,
            f"{D(row['fraction_2020_pct']):+.4f}".replace(".", ","),
            f"{D(row['whole_2020_pct']):+.4f}".replace(".", ","),
            "Сохраняется" if at_10["sign_preserved"] else "Теряется",
            funded,
            " / ".join(limits),
        ])
    main = bridge["pairs"]["B-M"]["stress_10"]
    sign = "сохраняется" if main["sign_preserved"] else "теряется"
    cash = "кассы хватает" if main["funded_without_buffer"] else "кассовой гарантии без запаса нет"
    return {
        "title": title,
        "answer": f"При 10 б.п. цены знак B-M {sign}, {cash}",
        "columns": [
            "Пара", "Доли, %", "Целые, %", "Знак при 10 б.п.",
            "Касса при 10 б.п. без запаса", "Предел цены, б.п. (запас 0 / 50)",
        ],
        "rows": rows,
        "note": (
            "Рост отношения от стартов книг. Доли 31.12.2019-31.12.2020, "
            "целые акции 31.12.2019-30.12.2020. Запас в б.п. от 100 000 USD на книгу. "
            "Предел требует сохранения знака и кассы на всех меньших точках сетки"
        ),
    }


def study():
    try:
        supplied = feed.cases()
        inputs = _indexed(supplied, lambda c: c["id"])
        cases = {name: execution(inputs.get(name)) for name in feed.SPECS}
        bridge = _bridge_result(inputs.get("FLAT"))
    except (KeyError, OSError):
        failure = _failed("UNKNOWN", "MISSING_INPUT")
        cases = {name: dict(failure) for name in feed.SPECS}
        bridge = {**failure, "pairs": {}, "books": {}}
    except (ValueError, TypeError):
        failure = _failed("STOP", "INPUT_CONFLICT")
        cases = {name: dict(failure) for name in feed.SPECS}
        bridge = {**failure, "pairs": {}, "books": {}}

    statuses = {case["status"] for case in cases.values()} | {bridge["status"]}
    status = "STOP" if "STOP" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "OK"
    summary = {"status": status, "boundary": BOUNDARY}
    if bridge["status"] == "OK":
        row = bridge["pairs"]["B-M"]
        summary["B-M"] = {
            "fraction_2020_pct": row["fraction_2020_pct"],
            "whole_2020_pct": row["whole_2020_pct"],
            "cash_shortage_at_10_bp_usd": row["stress_10"]["required_per_book_usd"],
        }
    return {"cases": cases, "bridge": bridge, "summary": summary, "panel": _panel(bridge)}
