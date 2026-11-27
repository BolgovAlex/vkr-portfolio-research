"""Check independent A/B receipts without reading outcome archives."""

import json
from pathlib import Path

p = Path(__file__).parent
a, b = (json.loads((p / f"{arm}.json").read_text()) for arm in ("A", "B"))
keys = (
    "signal",
    "execution",
    "security",
    "gamma",
    "fee_bps",
    "roster_count",
    "forecast_present_count",
    "roster_hash",
    "history_hash",
    "market_features_hash",
    "mature_label_matrix_hash",
    "forecast_hash",
    "recomputed_forecast_hash",
    "law_hash",
    "covariance_hash",
    "draw_hash",
    "mature_label_window",
    "prior_marks",
    "sources",
)
checks = {key: a[key] == b[key] for key in keys}
checks["target_weights"] = a["decision"]["target_hash"] == b["decision"]["target_hash"]
checks["submitted_weights"] = a["decision"]["weights"] == b["decision"]["weights"]
checks["submitted_orders"] = a["decision"]["orders"] == b["decision"]["orders"]
checks["target_audit"] = a["decision"]["target_audit"] == b["decision"]["target_audit"]
checks["risk_status"] = a["decision"]["risk_status"] == b["decision"]["risk_status"]
checks["a_fill_present"] = any(
    x[0] == a["execution"] and x[1] == a["security"] and float(x[2]) > 0 for x in a["fills"]
)
checks["b_original_fill_removed"] = not any(
    x[0] == b["execution"] and x[1] == b["security"] for x in b["fills"]
)
checks["independent_nav_error_zero"] = (
    a["maximum_independent_nav_error_usd"] == b["maximum_independent_nav_error_usd"] == "0"
)
checks["future_labels_changed"] = (
    a["future_label_rows_perturbed"] == 0 and b["future_label_rows_perturbed"] > 0
)
checks["mutation_changed"] = abs(b["mutation"]["used"] / a["mutation"]["used"] - 1.2) < 1e-12
assert all(checks.values()), checks
out = {
    "checks": checks,
    "signal": a["signal"],
    "execution": a["execution"],
    "security": a["security"],
    "mark_prices": {"A": a["mutation"]["used"], "B": b["mutation"]["used"]},
    "roster": a["roster_count"],
    "complete_forecasts": a["forecast_present_count"],
    "mature_label_window": a["mature_label_window"],
    "orders_count": len(a["decision"]["orders"]),
    "prior_mark_count": len(a["prior_marks"]),
    "future_label_rows_perturbed": b["future_label_rows_perturbed"],
    "risk_status": a["decision"]["risk_status"],
    "limit": a["limitations"],
    "data_lineage_limit": "Mutation enters execution marks only; raw adjusted bars, admissions and cached label snapshots are not regenerated from a changed raw quote. These independent reruns cannot prove no leakage at their upstream preparation.",
}
(p / "comparison.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
print(json.dumps(out, indent=2, ensure_ascii=False))
