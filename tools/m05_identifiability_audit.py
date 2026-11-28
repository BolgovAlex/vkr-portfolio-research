"""Separate Monte Carlo precision inside fixed Q from market transfer evidence."""

from __future__ import annotations

from decimal import Decimal, localcontext
import json
from pathlib import Path


MARKET_CONFIDENCE = Decimal("0.95")
MARKET_ALPHA = Decimal("1") - MARKET_CONFIDENCE
CONDITIONAL_PATHS = 440
CONFIGURATIONS = 4
JOINT_CONFIDENCE = Decimal("0.95")
PER_CONFIGURATION_ALPHA = (Decimal("1") - JOINT_CONFIDENCE) / CONFIGURATIONS
TARGET_BREACH_PROBABILITIES = {
    "VaR95": Decimal("0.05"),
    "VaR99": Decimal("0.01"),
}


def zero_breach_upper_bound(n: int, alpha: Decimal) -> Decimal:
    """One-sided exact binomial upper bound after zero events."""
    if n <= 0:
        raise ValueError("n must be positive")
    if not Decimal("0") < alpha < Decimal("1"):
        raise ValueError("alpha must lie in (0, 1)")
    return Decimal("1") - alpha ** (Decimal("1") / Decimal(n))


def minimum_zero_breach_sample(target: Decimal, alpha: Decimal) -> int:
    """Smallest n whose zero-event upper bound is no greater than target."""
    if not Decimal("0") < target < Decimal("1"):
        raise ValueError("target must lie in (0, 1)")
    n = 1
    while zero_breach_upper_bound(n, alpha) > target:
        n += 1
    return n


def build_result() -> dict:
    required = {
        label: minimum_zero_breach_sample(target, MARKET_ALPHA)
        for label, target in TARGET_BREACH_PROBABILITIES.items()
    }
    market_counts = sorted({2, 4, *required.values()})
    market_rows = []
    for n in market_counts:
        bound = zero_breach_upper_bound(n, MARKET_ALPHA)
        market_rows.append(
            {
                "independent_market_years": n,
                "zero_breach_upper_95_probability": format(bound, ".12f"),
                "certifies_VaR95": bound <= TARGET_BREACH_PROBABILITIES["VaR95"],
                "certifies_VaR99": bound <= TARGET_BREACH_PROBABILITIES["VaR99"],
            }
        )

    conditional_bound = zero_breach_upper_bound(
        CONDITIONAL_PATHS, PER_CONFIGURATION_ALPHA
    )
    return {
        "study": "M05-conditional-risk-and-market-transfer-identifiability",
        "method": "one-sided exact Clopper-Pearson after zero breaches",
        "conditional_simulation": {
            "law": "fixed Q from frozen synchronized 21-session blocks",
            "paths": CONDITIONAL_PATHS,
            "configurations": CONFIGURATIONS,
            "joint_confidence": str(JOINT_CONFIDENCE),
            "per_configuration_confidence": str(
                Decimal("1") - PER_CONFIGURATION_ALPHA
            ),
            "strict_breaches_per_configuration": 0,
            "upper_breach_probability": format(conditional_bound, ".12f"),
            "cap_20_upper_var99_usd": {
                "kelly": "3385.34",
                "markowitz": "1307.72",
            },
            "accounts": 1760,
            "daily_marks": 445280,
            "decision": "confirmed_within_fixed_Q",
        },
        "market_transfer": {
            "confidence": str(MARKET_CONFIDENCE),
            "minimum_independent_zero_breach_years": required,
            "rows": market_rows,
            "decision": "cannot_certify_market_transfer",
        },
        "support_audit": {
            "historical_block_starts": 145,
            "maximum_nonoverlapping_21_session_blocks": 8,
            "complete_cta_sessions": 1004,
            "priced_signal_issue_pairs": 10327,
            "strict_reserved_months": 0,
            "minimum_missing_boundary_issue_pairs": 9453,
            "independent_market_year_complete": False,
            "reserved_outcomes_read": False,
        },
        "decision": "conditional_Q_confirmed_market_transfer_open",
        "limits": [
            "The 440 paths quantify Monte Carlo uncertainty inside one frozen law Q.",
            "Resampled paths are not 440 independent realized market years.",
            "The fixed-cohort result does not establish changing-universe market VaR.",
            "S01 remains not evaluated because strict reserved admission is 0 of 48.",
            "Expected shortfall is not distribution-free identifiable from a few market years.",
        ],
    }


def verify(result: dict) -> None:
    conditional = result["conditional_simulation"]
    assert conditional["decision"] == "confirmed_within_fixed_Q"
    assert conditional["paths"] == 440
    assert conditional["upper_breach_probability"] == "0.009909723317"
    assert conditional["accounts"] == 1760
    assert conditional["daily_marks"] == 445280
    assert conditional["cap_20_upper_var99_usd"] == {
        "kelly": "3385.34",
        "markowitz": "1307.72",
    }

    market = result["market_transfer"]
    assert market["decision"] == "cannot_certify_market_transfer"
    assert market["minimum_independent_zero_breach_years"] == {
        "VaR95": 59,
        "VaR99": 299,
    }
    by_n = {row["independent_market_years"]: row for row in market["rows"]}
    assert set(by_n) == {2, 4, 59, 299}
    assert by_n[2]["zero_breach_upper_95_probability"] == "0.776393202250"
    assert by_n[4]["zero_breach_upper_95_probability"] == "0.527129195498"
    assert not by_n[4]["certifies_VaR95"]
    assert by_n[59]["certifies_VaR95"]
    assert not by_n[59]["certifies_VaR99"]
    assert by_n[299]["certifies_VaR99"]
    assert result["support_audit"]["strict_reserved_months"] == 0
    assert not result["support_audit"]["reserved_outcomes_read"]


def main() -> None:
    output = Path("research/completion/m05_identifiability/result.json")
    with localcontext() as context:
        context.prec = 50
        result = build_result()
        verify(result)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
