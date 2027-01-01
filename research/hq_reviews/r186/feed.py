"""Подготовленные случаи R23 с явной границей видимого исполнения."""

from fractions import Fraction as Q
import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHARED = HERE / "shared/cases.csv"
INPUTS = (
    "r23/results/astra/cases.csv",
    "r23/results/terra_b/second_attempt/costs.csv",
    "r23/results/terra_b/second_attempt/fills.csv",
    "r23/results/sol_2/output/ledger.csv",
    "r23/results/sol_2/output/visible_ledger.csv",
)
TEXT = "case_id order_id symbol side status reason scope l1_status".split()
COUNTS = "signal_ns arrival_ns delay_ms shares offset_bp q_lo q_hi initial_shares final_shares".split()
RATIOS = """signal_mid_usd arrival_mid_usd vwap_usd gross_usd movement_usd spread_usd depth_usd pre_fee_usd fee_usd total_usd slippage_bps_arrival total_bps_signal initial_settled_usd initial_reserved_usd initial_nav_usd final_settled_usd final_unsettled_usd released_reserve_usd final_nav_usd nav_change_usd""".split()
FIELDS = TEXT + COUNTS + RATIOS


def cases():
    """На UNKNOWN денежные поля относятся только к количеству q_lo."""
    with SHARED.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        if reader.fieldnames != FIELDS:
            raise ValueError("STOP schema")
        rows = []
        for row in reader:
            for field in COUNTS:
                row[field] = int(row[field])
            for field in RATIOS:
                row[field] = Q(row[field]) if row[field] else None
            rows.append(row)
        return rows
