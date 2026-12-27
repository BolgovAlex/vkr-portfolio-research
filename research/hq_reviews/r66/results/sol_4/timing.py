"""Два порядка замены входа и выхода для ценовой доходности"""

from collections import defaultdict
from fractions import Fraction


BP = 10_000


def wire(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else str(value)
    return value


def wire_row(row):
    return {key: wire(value) for key, value in row.items()}


def coordinates(record):
    signal_price = Fraction(record["signal_cents"], 100) if record["signal_cents"] is not None else None
    entry, exit_, end = (record[key] for key in ("entry_usd", "exit_usd", "end_usd"))
    basis_known = "BASIS" not in record["missing"]
    completed = record["status"] != "INCOMPLETE"
    calendar = end / signal_price - 1 if completed and basis_known and end is not None and signal_price is not None else None
    aligned = exit_ / entry - 1 if completed and basis_known and exit_ is not None and entry is not None else None
    metrics = {"aligned": aligned, "calendar": calendar, "entry_first_bp": None, "entry_second_bp": None,
               "exit_first_bp": None, "exit_second_bp": None, "entry_bp": None, "exit_bp": None,
               "total_shift_bp": None, "interaction_bp": None}
    if calendar is None or aligned is None or entry is None or exit_ is None or end is None or signal_price is None:
        return metrics
    swap_entry = end / entry - 1
    swap_exit = exit_ / signal_price - 1
    entry_first = BP * (swap_entry - calendar)
    entry_second = BP * (aligned - swap_exit)
    exit_first = BP * (swap_exit - calendar)
    exit_second = BP * (aligned - swap_entry)
    return {
        "aligned": aligned, "calendar": calendar,
        "entry_first_bp": entry_first, "entry_second_bp": entry_second,
        "exit_first_bp": exit_first, "exit_second_bp": exit_second,
        "entry_bp": (entry_first + entry_second) / 2, "exit_bp": (exit_first + exit_second) / 2,
        "total_shift_bp": BP * (aligned - calendar), "interaction_bp": entry_second - entry_first,
    }


def with_coordinates(records):
    return [{**record, **coordinates(record)} for record in records]


def mean(values):
    seq = list(values)
    return sum(seq, Fraction(0)) / len(seq) if seq else None


def summarize_timing(records):
    dates = defaultdict(list)
    for record in records:
        if record["status"] != "INCOMPLETE":
            dates[record["signal"]].append(record)
    by_date = []
    flat = []
    for signal, group in sorted(dates.items()):
        known = [row for row in group if row["total_shift_bp"] is not None]
        flat.extend(known)
        extremes = max(known, key=lambda row: abs(row["total_shift_bp"]), default=None)
        by_date.append({
            "scope": "SIGNAL", "signal": signal, "complete_keys": len(group), "known_price_pairs": len(known),
            "gross_unknown_with_known_prices": sum(row["status"] == "UNKNOWN" for row in known),
            "mean_calendar_bp": mean(BP * row["calendar"] for row in known),
            "mean_aligned_bp": mean(BP * row["aligned"] for row in known),
            "mean_entry_bp": mean(row["entry_bp"] for row in known), "mean_exit_bp": mean(row["exit_bp"] for row in known),
            "mean_total_shift_bp": mean(row["total_shift_bp"] for row in known),
            "mean_abs_shift_bp": mean(abs(row["total_shift_bp"]) for row in known),
            "mean_abs_entry_bp": mean(abs(row["entry_bp"]) for row in known),
            "mean_abs_exit_bp": mean(abs(row["exit_bp"]) for row in known),
            "above_zero": sum(row["total_shift_bp"] > 0 for row in known),
            "below_zero": sum(row["total_shift_bp"] < 0 for row in known),
            "same": sum(row["total_shift_bp"] == 0 for row in known),
            "worst_price_shift_key": extremes["security_id"] if extremes else None,
            "worst_price_shift_bp": extremes["total_shift_bp"] if extremes else None,
        })
    worst = max(flat, key=lambda row: abs(row["total_shift_bp"]), default=None)
    included = [row for row in by_date if row["known_price_pairs"]]
    all_row = {"scope": "EQUAL_DATE_MEAN", "signal": None}
    for key in ("complete_keys", "known_price_pairs", "gross_unknown_with_known_prices", "above_zero", "below_zero", "same"):
        all_row[key] = sum(row[key] for row in by_date)
    for key in ("mean_calendar_bp", "mean_aligned_bp", "mean_entry_bp", "mean_exit_bp", "mean_total_shift_bp",
                "mean_abs_shift_bp", "mean_abs_entry_bp", "mean_abs_exit_bp"):
        all_row[key] = mean(row[key] for row in included)
    all_row.update({"worst_price_shift_key": f"{worst['signal']}/{worst['security_id']}" if worst else None,
                    "worst_price_shift_bp": worst["total_shift_bp"] if worst else None})
    return {"by_date": [wire_row(row) for row in by_date], "overall": wire_row(all_row)}
