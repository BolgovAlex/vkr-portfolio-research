"""Отдельный стоимостной пример с ухудшением условной цены."""

from collections import defaultdict
from fractions import Fraction
from math import ceil, floor

from source import BASE_FEE, MICRO_PER_CENT, REFERENCE_FEE, SCOPE, direction, slack

EXTRA_BP = REFERENCE_FEE - BASE_FEE
ROUNDING = ("FRACTIONAL", "FLOOR", "CEIL")
AMOUNT_FIELDS = (
    "surcharge_micro", "cap_micro", "rounding_micro", "fee_reprice_micro",
    "additional_micro", "difference_micro",
)


def order_concessions(trade):
    shares = abs(trade["signed_qty"])
    sign = direction(trade)
    price, limit = trade["price_cents"], trade["limit_cents"]
    cap = slack(trade)
    ideal = Fraction(EXTRA_BP * price, MICRO_PER_CENT)
    capped = min(cap, ideal)
    surcharge = EXTRA_BP * shares * price
    for rounding, request in zip(ROUNDING, (ideal, floor(ideal), ceil(ideal)), strict=True):
        step = min(cap, request)
        fee_reprice = BASE_FEE * sign * shares * step
        additional = MICRO_PER_CENT * shares * step + fee_reprice
        yield {
            "model": trade["model"], "fee_bp": BASE_FEE, "reference_fee_bp": REFERENCE_FEE,
            "execution": trade["execution"], "security_id": trade["security_id"],
            "symbol": trade["symbol"], "side": "BUY" if sign > 0 else "SELL",
            "shares": shares, "price_cents": price, "limit_cents": limit,
            "slack_cents": cap, "slack": "ZERO" if cap == 0 else "POSITIVE",
            "rounding": rounding, "ideal_delta_cents": ideal, "capped_ideal_cents": capped,
            "rounded_request_cents": request, "delta_cents": step,
            "adverse_price_cents": price + sign * step,
            "surcharge_micro": surcharge, "cap_micro": MICRO_PER_CENT * shares * (capped - ideal),
            "rounding_micro": MICRO_PER_CENT * shares * (step - capped),
            "fee_reprice_micro": fee_reprice, "additional_micro": additional,
            "difference_micro": additional - surcharge, "scope": SCOPE,
        }


def concession_tables(trades):
    lines = [row for trade in trades for row in order_concessions(trade)]
    groups = defaultdict(list)
    for row in lines:
        model, rounding, band, side = row["model"], row["rounding"], row["slack"], row["side"]
        for key in ((model, rounding, "ALL", "ALL"), (model, rounding, band, "ALL"),
                    (model, rounding, band, side)):
            groups[key].append(row)

    for model in {row["model"] for row in lines}:
        for rounding in ROUNDING:
            for band in ("ZERO", "POSITIVE"):
                groups.setdefault((model, rounding, band, "ALL"), [])

    summary = [
        {
            "model": model, "fee_bp": BASE_FEE, "reference_fee_bp": REFERENCE_FEE,
            "rounding": rounding, "slack": band, "side": side,
            "orders": len(rows), "shares": sum(row["shares"] for row in rows),
            **{name: sum(row[name] for row in rows) for name in AMOUNT_FIELDS},
            "scope": SCOPE,
        }
        for (model, rounding, band, side), rows in sorted(groups.items())
    ]
    return {"concession_lines.csv": lines, "concession_summary.csv": summary}
