"""Изолированное испытание лимитов на вымышленных ценах."""

from collections import defaultdict
from fractions import Fraction

from execution import MARKS, MICRO_PER_CENT, fill, prepare_orders, settle_orders

BANDS = (
    ("1_BP", {"band_bp": 1}),
    ("5_BP", {"band_bp": 5}),
    ("10_BP", {"band_bp": 10}),
    ("25_BP", {"band_bp": 25}),
    ("1_CENT", {"band_cents": 1}),
)
SYMBOLS = ("TEST_A", "TEST_B")
OPENING_CASH = 100_000_000_000


def prepare_trials(signal_rows):
    plans = []
    seen = set()
    for row in signal_rows:
        month = row["month"]
        if not month or month in seen:
            raise ValueError(f"STOP пустой или повторный учебный месяц {month!r}")
        seen.add(month)
        if (int(row["mark_a"]), int(row["mark_b"])) != MARKS:
            raise ValueError(f"STOP учебные отметки вне контракта {month}")
        for label, band in BANDS:
            for column, symbol in enumerate(SYMBOLS):
                one = (int(column == 0), int(column == 1))
                for side, old, target in (("BUY", (0, 0), one), ("SELL", one, (0, 0))):
                    plan = prepare_orders(old, target, OPENING_CASH, **band)
                    plans.append((month, label, column, symbol, side, plan))
    return plans


def execute_trials(plans, later_rows):
    prices = {}
    for row in later_rows:
        month = row["month"]
        if month in prices:
            raise ValueError(f"STOP дубликат учебной цены {month}")
        prices[month] = tuple(int(row[field]) if row[field] != "" else None for field in ("price_a", "price_b"))
    if prices.keys() != {plan[0] for plan in plans}:
        raise ValueError("STOP учебные календари не совпадают")

    trials = []
    for month, band, column, issue, side, plan in plans:
        close = prices[month]
        result = settle_orders(plan, close)
        qty = result["filled"][column]
        price = close[column]
        mark = MARKS[column]
        limit = plan.limits[column]
        direction = 1 if side == "BUY" else -1
        bp_per_cent = 10_000 // mark
        if plan.submitted[column] != direction or price is None:
            raise ValueError(f"STOP неверная учебная заявка {issue}, {month}")
        trials.append({
            "month": month, "band": band, "series": issue, "side": side,
            "mark_cents": mark, "limit_cents": limit, "conditional_later_cents": price,
            "submitted": plan.submitted[column], "filled": qty,
            "allowed_adverse_bp": direction * (limit - mark) * bp_per_cent,
            "offered_move_bp": direction * (price - mark) * bp_per_cent,
            "execution_move_bp": direction * (price - mark) * bp_per_cent if qty else None,
            "reserve_micro": result["reserve"], "paid_micro": result["paid"],
            "sale_micro": result["sale"], "fee_micro": result["fee"],
            "status": "CONDITIONAL_FILL" if qty else "LIMIT_MISS",
        })
    return trials


def ratio(numerator, denominator):
    return str(Fraction(numerator, denominator)) if denominator else None


def stress_summary(trials):
    groups = defaultdict(list)
    for row in trials:
        band = row["band"]
        groups[band, "ALL", "ALL"].append(row)
        groups[band, row["series"], row["side"]].append(row)
    output = []
    for (band, series, side), rows in groups.items():
        fills = [row for row in rows if row["filled"]]
        moves = [row["execution_move_bp"] for row in fills]
        gross = sum(row["conditional_later_cents"] * MICRO_PER_CENT for row in fills)
        fee = sum(row["fee_micro"] for row in fills)
        misses = len(rows) - len(fills)
        output.append({
            "band": band, "series": series, "side": side,
            "trials": len(rows), "conditional_fills": len(fills), "limit_misses": misses,
            "miss_fraction_exact": ratio(misses, len(rows)), "adverse_fills": sum(move > 0 for move in moves),
            "signed_move_avg_bp_exact": ratio(sum(moves), len(fills)),
            "positive_move_avg_bp_per_fill_exact": ratio(sum(max(0, move) for move in moves), len(fills)),
            "max_adverse_move_bp": max(0, max(moves)) if moves else None,
            "fee_micro": fee, "gross_micro": gross, "fee_bp_exact": ratio(fee * 10_000, gross),
        })
    return output


def contract_examples():
    cases = (
        ("LIMIT_TOUCH", (0, 2), (1, 0), 10_013_003, (1001, 1998)),
        ("ONE_MICRO_SHORT_NO_REALLOCATION", (0, 0), (1, 1), 30_039_008, (1002, 2000)),
        ("SALE_NOT_SPENDABLE", (0, 1), (1, 0), 0, (1000, 2000)),
        ("MISSING_PRICE", (0, 0), (1, 0), 10_013_003, (None, 2000)),
        ("INVALID_PRICE", (0, 0), (1, 0), 10_013_003, (0, 2000)),
    )
    output = []
    for name, old, target, cash, prices in cases:
        args = {"old": old, "target": target, "cash": cash, "prices": prices}
        row = {"case": name, "input": args}
        try:
            row.update(status="OK", result=fill(**args))
        except ValueError as error:
            row.update(status=str(error).split(" ", 1)[0], error=str(error))
        output.append(row)
    return output
