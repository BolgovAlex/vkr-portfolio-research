"""Изолированное сравнение двух лимитов на вымышленных ценах."""

from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction
from typing import NamedTuple

from execution import MICRO_PER_CENT, prepare, prepare_one_cent, settle

OPENING_CASH = 100_000_000_000
BANDS = (("10_BP", prepare), ("ONE_CENT", prepare_one_cent))


class Trial(NamedTuple):
    mode: str
    month: str
    band: str
    column: int
    direction: int
    mark: int
    package: dict


def _month(value):
    if date.fromisoformat(value + "-01").isoformat()[:7] != value:
        raise ValueError(f"STOP неверный учебный месяц {value!r}")
    return value


def prepare_trials(mode, signal_rows):
    """Фиксировать все заявки до чтения отдельной таблицы следующих цен."""
    plans = []
    seen = set()
    for signal in signal_rows:
        month = _month(signal["month"])
        if month in seen:
            raise ValueError(f"STOP повторный сигнал {month}")
        seen.add(month)
        marks = int(signal["mark_a"]), int(signal["mark_b"])
        for column, mark in enumerate(marks):
            one = int(column == 0), int(column == 1)
            for direction, old, target in ((1, (0, 0), one), (-1, one, (0, 0))):
                for band, formulate in BANDS:
                    package = formulate(old, target, OPENING_CASH, marks)
                    if package["submitted"][column] != direction:
                        raise ValueError(f"STOP учебная заявка не подана целиком {mode}, {month}")
                    plans.append(Trial(mode, month, band, column, direction, mark, package))
    return plans


def next_quotes(rows):
    by_month = {}
    for row in rows:
        month = _month(row["month"])
        if month in by_month:
            raise ValueError(f"STOP повторная строка следующей цены {month}")
        a, b = row["price_a"], row["price_b"]
        by_month[month] = int(a) if a != "" else None, int(b) if b != "" else None
    return by_month


def ratio(numerator, denominator):
    return str(Fraction(numerator, denominator)) if denominator else None


def execute_trials(plans, quotes):
    if {plan.month for plan in plans} != quotes.keys():
        raise ValueError("STOP учебные месяцы заявок и следующих цен не совпадают")

    output = []
    for plan in plans:
        price = quotes[plan.month][plan.column]
        isolated_prices = (price, None) if plan.column == 0 else (None, price)
        result = settle(plan.package, isolated_prices) if price is not None else None
        quantity = result["filled"][plan.column] if result is not None else None
        limit = plan.package["limits"][plan.column]
        move = plan.direction * (price - plan.mark) if price is not None else None
        offered_bp = ratio(move * 10_000, plan.mark) if move is not None else None
        offered_pct = ratio(move * 100, plan.mark) if move is not None else None
        status = "UNKNOWN" if result is None else "CONDITIONAL_FILL" if quantity else "LIMIT_MISS"
        output.append({
            "mode": plan.mode, "month": plan.month, "series": ("TEST_A", "TEST_B")[plan.column],
            "side": "BUY" if plan.direction == 1 else "SELL",
            "band": plan.band, "mark_cents": plan.mark, "conditional_price_cents": price,
            "limit_cents": limit, "allowed_adverse_ticks": plan.direction * (limit - plan.mark),
            "submitted": plan.direction, "filled": quantity, "offered_move_cents": move,
            "offered_move_pct": offered_pct, "offered_move_bp": offered_bp,
            "executed_move_pct": offered_pct if quantity else None,
            "executed_move_bp": offered_bp if quantity else None,
            "reserve_micro": plan.package["reserve"],
            "paid_micro": result["paid"] if result is not None else None,
            "sale_micro": result["sale"] if result is not None else None,
            "fee_micro": result["fee"] if result is not None else None,
            "status": status,
        })
    return output


def execution_summary(trials):
    groups = defaultdict(list)
    for row in trials:
        groups[row["mode"], row["band"], "ALL", "ALL"].append(row)
        groups[row["mode"], row["band"], row["series"], row["side"]].append(row)

    output = []
    for (mode, band, series, side), rows in groups.items():
        fills = [row for row in rows if row["status"] == "CONDITIONAL_FILL"]
        offered = [Fraction(row["offered_move_bp"]) for row in rows if row["offered_move_bp"] is not None]
        executed = [Fraction(row["executed_move_bp"]) for row in fills]
        gross = sum(row["conditional_price_cents"] for row in fills) * MICRO_PER_CENT
        fee = sum(row["fee_micro"] for row in fills)
        adverse = sum(value > 0 for value in offered)
        misses = sum(row["status"] == "LIMIT_MISS" for row in rows)
        unknown = len(rows) - len(offered)
        output.append({
            "mode": mode, "band": band, "series": series, "side": side,
            "submitted": len(rows), "known_following_prices": len(offered), "unknown": unknown,
            "adverse_offer_count": adverse,
            "adverse_offer_fraction_submitted": ratio(adverse, len(rows)) if not unknown else None,
            "limit_miss_count": misses,
            "limit_miss_fraction_submitted": ratio(misses, len(rows)) if not unknown else None,
            "conditional_fills": len(fills), "adverse_fills": sum(value > 0 for value in executed),
            "mean_positive_offer_bp_per_submission": (
                ratio(sum(max(0, value) for value in offered), len(rows)) if not unknown else None
            ),
            "mean_signed_execution_bp": ratio(sum(executed), len(fills)),
            "max_adverse_execution_bp": str(max(0, max(executed))) if executed else None,
            "fee_micro": fee, "gross_micro": gross, "fee_bp_on_gross": ratio(fee * 10_000, gross),
        })
    return output


def tick_decomposition(trials):
    paired = defaultdict(dict)
    for row in trials:
        key = row["mode"], row["month"], row["series"], row["side"]
        if row["band"] in paired[key]:
            raise ValueError(f"STOP повторная заявка в сравнении {key}")
        paired[key][row["band"]] = row

    by_range = defaultdict(Counter)
    mode_sizes = Counter()
    for key, pair in paired.items():
        mode = key[0]
        if pair.keys() != {"10_BP", "ONE_CENT"}:
            raise ValueError("STOP для сравнения нужны оба лимита")
        bp, cent = pair["10_BP"], pair["ONE_CENT"]
        if (bp["mark_cents"], bp["offered_move_cents"]) != (cent["mark_cents"], cent["offered_move_cents"]):
            raise ValueError("STOP разная ценовая база сравнения лимитов")
        ticks = bp["allowed_adverse_ticks"]
        row = by_range[mode, ticks]
        mode_sizes[mode] += 1
        row["paired_submissions"] += 1
        if bp["status"] == "UNKNOWN" or cent["status"] == "UNKNOWN":
            row["unknown"] += 1
            continue
        adverse = bp["offered_move_cents"] > 0
        missed_bp, missed_cent = bp["status"] == "LIMIT_MISS", cent["status"] == "LIMIT_MISS"
        row["adverse_offer_count"] += adverse
        row["miss_10bp"] += missed_bp
        row["miss_1cent"] += missed_cent
        row["miss_10bp_only"] += missed_bp and not missed_cent
        row["miss_1cent_only"] += missed_cent and not missed_bp
    output = []
    for (mode, ticks), row in sorted(by_range.items()):
        gap = row["miss_10bp"] - row["miss_1cent"]
        output.append({
            "mode": mode, "relative_allowed_ticks": ticks,
            "first_mark_cents_in_range": max(1, ticks * 1000),
            "last_mark_cents_in_range": (ticks + 1) * 1000 - 1,
            **{name: row[name] for name in (
                "paired_submissions", "unknown", "adverse_offer_count", "miss_10bp", "miss_1cent",
                "miss_10bp_only", "miss_1cent_only",
            )},
            "miss_difference_10bp_minus_1cent": gap,
            "share_difference_on_mode_submission_base": ratio(gap, mode_sizes[mode]) if not row["unknown"] else None,
        })
    return output


def tick_thresholds():
    rows = []
    for step in (1, 2, 3):
        at = 1000 * step
        for position, mark in (("BEFORE", at - 1), ("AT", at)):
            buy = prepare((0, 0), (1, 0), OPENING_CASH, (mark, mark))
            sell = prepare((1, 0), (0, 0), 0, (mark, mark))
            maximum = buy["limits"][0] - mark
            rows.append({
                "extra_tick_number": step, "boundary": position, "mark_cents": mark,
                "allowed_adverse_ticks_10bp": maximum, "buy_limit_cents": buy["limits"][0],
                "sell_limit_cents": sell["limits"][0], "allowed_move_pct": ratio(maximum * 100, mark),
                "allowed_move_bp": ratio(maximum * 10_000, mark),
            })
    return rows


def contract_examples():
    cases = (
        ("LIMIT_TOUCH", (0, 2), (1, 0), 10_013_003, (1000, 2000), (1001, 1998)),
        ("NO_REASSIGNMENT", (0, 0), (1, 1), 30_039_008, (1000, 2000), (1002, 2000)),
        ("NO_ORDER_WITHOUT_PRICE", (0, 0), (1, 0), 10_013_003, (1000, 2000), (1001, None)),
        ("MISSING_PRICE_OF_SUBMITTED_ORDER", (0, 0), (1, 0), 10_013_003, (1000, 2000), (None, 2000)),
        ("INVALID_PRICE", (0, 0), (1, 0), 10_013_003, (1000, 2000), (0, 2000)),
        ("SALE_NOT_YET_SPENDABLE", (0, 1), (1, 0), 0, (1000, 2000), (None, 2000)),
    )
    output = []
    for label, old, target, cash, marks, prices in cases:
        package = prepare(old, target, cash, marks)
        row = {"case": label, "old": old, "target": target, "cash": cash, "marks": marks,
               "package": package, "prices": prices}
        try:
            row.update(status="OK", result=settle(package, prices))
        except ValueError as error:
            row.update(status=str(error).split(" ", 1)[0], error=str(error))
        output.append(row)
    return output
