"""Independent dimensional arithmetic; this file never imports the ledger/tests.

Expected constants are written separately from the expressions below. All market
prices, fees and scenario amounts are synthetic. The two dimensional examples
use documented per-share event amounts but hypothetical holdings, not trades.
Successful arithmetic does not prove entitlement rules or runtime rejections.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, ROUND_FLOOR
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import platform


ROOT = Path(__file__).resolve().parents[1]
D = Decimal

# These are independently stated hand-calculated answers, not fixture imports.
EXPECTED = {
    "C01_nominal_split": {"before_nav": "1050", "after_quantity": "20", "after_price": "50", "after_cash": "50", "after_nav": "1050"},
    "C02_normalized_split": {"normalized_quantity_before": "20", "normalized_quantity_after": "20", "normalized_price_before": "50", "normalized_price_after": "50", "scale_before": "2", "scale_after": "1", "nominal_quantity_after": "20", "after_nav": "1050"},
    "C03_duplicate_split": {"required_quantity_after_rejection": "20", "required_price_after_rejection": "50", "required_cash_after_rejection": "50", "required_nav_after_rejection": "1050", "wrong_repeat_quantity": "40", "wrong_repeat_price": "25", "wrong_repeat_nav": "1050"},
    "C04_dividend_payment_reinvestment": {"claim": "100", "cash_before_payment": "0", "nav_without_ex_mark": None, "known_without_ex_mark": "100", "ex_nav": "1000", "cash_after_payment": "100", "payment_nav": "1000", "reinvestment_cash": "9", "reinvestment_quantity": "11", "reinvestment_nav": "999"},
    "C05_external_distribution": {"parent_quantity": "80", "child_quantity": "10", "before_nav": "4000", "after_nav": "4000"},
    "C06_fraction_unknown_cash": {"entitlement": "12.5", "whole_quantity": "12", "fraction_quantity": "0.5", "known_subtotal": "4980", "total_while_unknown": None, "cash_before_payment": "0", "confirmed_claim": "20", "nav_after_confirmation": "5000", "cash_after_payment": "20", "nav_after_payment": "5000"},
    "C07_external_security_locked": {"held_child_quantity": "10", "saleable_child_quantity": "0", "child_value": "400", "cash_after_required_rejection": "0", "nav_after_required_rejection": "4000"},
    "C08_permitted_sale_with_fee": {"gross_proceeds": "400", "fee": "2", "net_cash": "398", "child_quantity_after_sale": "0", "after_nav": "3998", "nav_change": "-2"},
    "AAPL_dimensional_example": {"dividend_per_normalized_unit": "0.205", "hypothetical_nominal_quantity": "100", "equivalent_normalized_quantity": "400", "nominal_claim": "82", "normalized_claim": "82", "wrong_mixed_units_claim": "20.5"},
    "PFE_dimensional_example": {"hypothetical_nominal_quantity": "100", "nominal_cash_claim": "38", "unconverted_provider_amount_times_nominal_quantity": "36.0531"},
}


def calculations() -> dict:
    results = {}
    quantity, price, cash, split = D("10"), D("100"), D("50"), D("2")
    results["C01_nominal_split"] = {
        "before_nav": quantity * price + cash,
        "after_quantity": quantity * split,
        "after_price": price / split,
        "after_cash": cash,
        "after_nav": (quantity * split) * (price / split) + cash,
    }

    # Rational unit conversion, independent of any Decimal ledger algorithm.
    b, q, p, k = Fraction(2), Fraction(10), Fraction(100), Fraction(2)
    results["C02_normalized_split"] = {
        "normalized_quantity_before": b * q,
        "normalized_quantity_after": (b / k) * (q * k),
        "normalized_price_before": p / b,
        "normalized_price_after": (p / k) / (b / k),
        "scale_before": b, "scale_after": b / k,
        "nominal_quantity_after": q * k,
        "after_nav": (b / k) * (q * k) * ((p / k) / (b / k)) + Fraction(50),
    }

    # This is a conditional identity, not a claim that code rejected the replay.
    first_q, first_p = quantity * split, price / split
    results["C03_duplicate_split"] = {
        "required_quantity_after_rejection": first_q,
        "required_price_after_rejection": first_p,
        "required_cash_after_rejection": cash,
        "required_nav_after_rejection": first_q * first_p + cash,
        "wrong_repeat_quantity": first_q * split,
        "wrong_repeat_price": first_p / split,
        "wrong_repeat_nav": first_q * split * (first_p / split) + cash,
    }

    q, dividend, ex_price, fee = D("10"), D("10"), D("90"), D("1")
    claim, cash_before, reinvest_q = q * dividend, D("0"), D("1")
    reinvest_cash = claim - reinvest_q * ex_price - fee
    results["C04_dividend_payment_reinvestment"] = {
        "claim": claim, "cash_before_payment": cash_before,
        "nav_without_ex_mark": None, "known_without_ex_mark": claim,
        "ex_nav": q * ex_price + claim,
        "cash_after_payment": claim, "payment_nav": q * ex_price + claim,
        "reinvestment_cash": reinvest_cash, "reinvestment_quantity": q + reinvest_q,
        "reinvestment_nav": (q + reinvest_q) * ex_price + reinvest_cash,
    }

    parent_q, cum_p, ex_p, child_p, ratio = D("80"), D("50"), D("45"), D("40"), D("0.125")
    child_q = parent_q * ratio
    results["C05_external_distribution"] = {
        "parent_quantity": parent_q, "child_quantity": child_q,
        "before_nav": parent_q * cum_p,
        "after_nav": parent_q * ex_p + child_q * child_p,
    }

    parent_q = D("100")
    entitlement = parent_q * ratio
    whole = entitlement.to_integral_value(rounding=ROUND_FLOOR)
    fraction = entitlement - whole
    subtotal = parent_q * ex_p + whole * child_p
    # An explicit later synthetic confirmation; NEVER fraction * market price.
    later_confirmed_cash = D("20")
    results["C06_fraction_unknown_cash"] = {
        "entitlement": entitlement, "whole_quantity": whole, "fraction_quantity": fraction,
        "known_subtotal": subtotal, "total_while_unknown": None,
        "cash_before_payment": D("0"), "confirmed_claim": later_confirmed_cash,
        "nav_after_confirmation": subtotal + later_confirmed_cash,
        "cash_after_payment": later_confirmed_cash,
        "nav_after_payment": subtotal + later_confirmed_cash,
    }

    parent_q, child_q, child_saleable = D("80"), D("10"), D("0")
    results["C07_external_security_locked"] = {
        "held_child_quantity": child_q, "saleable_child_quantity": child_saleable,
        "child_value": child_q * child_p, "cash_after_required_rejection": D("0"),
        "nav_after_required_rejection": parent_q * ex_p + child_q * child_p,
    }
    sale_fee, sale_quantity = D("2"), D("10")
    proceeds = sale_quantity * child_p
    after_nav = parent_q * ex_p + proceeds - sale_fee
    results["C08_permitted_sale_with_fee"] = {
        "gross_proceeds": proceeds, "fee": sale_fee,
        "net_cash": proceeds - sale_fee,
        "child_quantity_after_sale": child_q - sale_quantity,
        "after_nav": after_nav,
        "nav_change": after_nav - (parent_q * ex_p + child_q * child_p),
    }

    # Hypothetical holdings; neither example reconstructs any market quotation.
    old_shares, nominal_dividend, apple_split = D("100"), D("0.82"), D("4")
    normalized_dividend = nominal_dividend / apple_split
    results["AAPL_dimensional_example"] = {
        "dividend_per_normalized_unit": normalized_dividend,
        "hypothetical_nominal_quantity": old_shares,
        "equivalent_normalized_quantity": old_shares * apple_split,
        "nominal_claim": old_shares * nominal_dividend,
        "normalized_claim": old_shares * apple_split * normalized_dividend,
        "wrong_mixed_units_claim": old_shares * normalized_dividend,
    }
    results["PFE_dimensional_example"] = {
        "hypothetical_nominal_quantity": D("100"),
        "nominal_cash_claim": D("100") * D("0.38"),
        "unconverted_provider_amount_times_nominal_quantity": D("100") * D("0.360531"),
    }
    return results


def canonical(value):
    if isinstance(value, dict):
        return {k: canonical(v) for k, v in value.items()}
    if isinstance(value, Fraction):
        if value.denominator == 1:
            return str(value.numerator)
        return str(value)
    if isinstance(value, Decimal):
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "independent_arithmetic.json")
    args = parser.parse_args()
    computed = canonical(calculations())
    checks = []
    for name, expected in EXPECTED.items():
        actual = computed[name]
        differences = {key: {"expected": value, "calculated": actual.get(key)}
                       for key, value in expected.items() if actual.get(key) != value}
        checks.append({
            "case_id": name,
            "kind": "conditional_identity_not_runtime_rejection" if name in {"C03_duplicate_split", "C07_external_security_locked"} else "arithmetic_and_units",
            "expected_constants": expected, "independently_calculated": actual,
            "passed": not differences, "differences": differences,
        })
    passed = all(c["passed"] for c in checks)
    report = {
        "executed_at_utc": datetime.now(timezone.utc).isoformat(),
        "python_version": platform.python_version(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "method": "Separate literal answers compared to Decimal/Fraction formulas; no ledger or test imports and no fixture values loaded",
        "control_market_prices_and_fees": "synthetic",
        "dimensional_examples": "Documented event rates with hypothetical holdings; no reconstructed real quotations or portfolio run",
        "primary_source_verification_performed_by_this_script": False,
        "runtime_rejection_behavior_tested_by_this_script": False,
        "checks_run": len(checks), "all_passed": passed, "checks": checks,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Independent arithmetic: {sum(c['passed'] for c in checks)}/{len(checks)} passed; wrote {args.output}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
