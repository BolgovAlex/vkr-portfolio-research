"""Чувствительность четырех вымышленных заявок к изменению цены закрытия"""

from fractions import Fraction
from typing import NamedTuple, TypedDict


MICRO_PER_CENT = 10_000
BP_SCALE = 10_000
FEE_BP = 3
START_MICRO = 100_000 * 1_000_000


class Order(NamedTuple):
    security_id: str
    change: int
    mark_cents: int
    close_cents: int
    limit_cents: int

    @property
    def direction(self):
        return 1 if self.change > 0 else -1

    @property
    def side(self):
        return "BUY" if self.change > 0 else "SELL"

    @property
    def signal_micro(self):
        return abs(self.change) * self.mark_cents * MICRO_PER_CENT


ORDERS = (
    Order("SYNTHETIC_01", 10, 200, 210, 210),
    Order("SYNTHETIC_02", -15, 203, 193, 193),
    Order("SYNTHETIC_03", 5, 20_000, 20_950, 21_000),
    Order("SYNTHETIC_04", -4, 500, 474, 475),
)
SHOCKS_BP = (Fraction(0), Fraction(24), Fraction(5000, 203), Fraction(25),
             Fraction(251, 10), Fraction(101, 4), Fraction(253, 10), Fraction(30))


class Detail(TypedDict):
    shock_bp: str
    security_id: str
    side: str
    change: int
    mark_cents: int
    close_cents: int
    limit_cents: int
    shifted_close_cents: int
    adverse_ticks: int
    filled: int
    gross_micro: int
    base_micro: int
    drift_micro: int
    fee_micro: int
    cost_micro: int
    rejected_signal_micro: int


def _slack_cents(order: Order) -> int:
    return order.direction * (order.limit_cents - order.close_cents)


def _threshold(order: Order):
    slack = _slack_cents(order)
    # Половина следующего цента остается внутри только при четном лимите
    boundary = Fraction((2 * slack + 1) * BP_SCALE, 2 * order.mark_cents)
    return {**order._asdict(), "side": order.side, "slack_cents": slack,
            "threshold_bp": str(boundary), "inclusive": order.limit_cents % 2 == 0,
            "baseline_passes": slack >= 0}


def _price_and_cost(order: Order, shock_bp: Fraction) -> Detail:
    delta_cents = order.direction * order.mark_cents * shock_bp / BP_SCALE
    close_cents = round(order.close_cents + delta_cents)
    adverse_ticks = order.direction * (close_cents - order.close_cents)
    filled = order.change if adverse_ticks <= _slack_cents(order) else 0
    gross = abs(filled) * close_cents * MICRO_PER_CENT
    fee = gross * FEE_BP // BP_SCALE
    drift = filled * (close_cents - order.mark_cents) * MICRO_PER_CENT
    return {
        "shock_bp": str(shock_bp), "security_id": order.security_id, "side": order.side,
        "change": order.change, "mark_cents": order.mark_cents, "close_cents": order.close_cents,
        "limit_cents": order.limit_cents, "shifted_close_cents": close_cents,
        "adverse_ticks": adverse_ticks, "filled": filled, "gross_micro": gross,
        "base_micro": order.signal_micro if filled else 0,
        "drift_micro": drift, "fee_micro": fee, "cost_micro": drift + fee,
        "rejected_signal_micro": 0 if filled else order.signal_micro,
    }


def _summarize(rows: list[Detail], submitted_signal_micro: int):
    fills = [row for row in rows if row["filled"]]
    cost_micro = sum(row["cost_micro"] for row in rows)
    rejected_signal_micro = sum(row["rejected_signal_micro"] for row in rows)
    return {
        "shock_bp": rows[0]["shock_bp"], "submitted": len(rows), "fills": len(fills),
        "rejected": len(rows) - len(fills), "filled_shares": sum(abs(row["filled"]) for row in fills),
        "gross_micro": sum(row["gross_micro"] for row in rows),
        "base_micro": sum(row["base_micro"] for row in rows),
        "drift_micro": sum(row["drift_micro"] for row in rows),
        "fee_micro": sum(row["fee_micro"] for row in rows), "cost_micro": cost_micro,
        "cost_bp": str(Fraction(BP_SCALE * cost_micro, START_MICRO)),
        "rejected_signal_micro": rejected_signal_micro,
        "rejected_signal_share": str(Fraction(rejected_signal_micro, submitted_signal_micro)),
        "filled_ids": " ".join(row["security_id"] for row in fills),
    }


def shock_analysis():
    submitted_signal_micro = sum(order.signal_micro for order in ORDERS)
    groups = [[_price_and_cost(order, level) for order in ORDERS] for level in SHOCKS_BP]
    return {
        "summary": {"scope": "SYNTHETIC_ONLY", "start_micro": START_MICRO, "fee_bp": FEE_BP,
                    "submitted_signal_micro": submitted_signal_micro,
                    "shock_levels_bp": [str(level) for level in SHOCKS_BP]},
        "rows": {"shock_thresholds.csv": [_threshold(order) for order in ORDERS],
                 "shock_grid.csv": [_summarize(group, submitted_signal_micro) for group in groups],
                 "shock_detail.csv": [row for group in groups for row in group]},
    }
