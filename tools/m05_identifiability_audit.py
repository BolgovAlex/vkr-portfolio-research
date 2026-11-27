"""Audit whether the available annual paths can certify the M05 VaR limits.

This module deliberately does not estimate VaR or ES.  It computes the most
favourable one-sided Clopper-Pearson bound after zero observed breaches and
the minimum independent sample size required to certify a target breach
probability at the chosen confidence level.
"""

from __future__ import annotations

from decimal import Decimal, localcontext
import json
from pathlib import Path


CONFIDENCE = Decimal("0.95")
ALPHA = Decimal("1") - CONFIDENCE
OBSERVED_INDEPENDENT_COUNTS = (2, 4)
TARGET_BREACH_PROBABILITIES = {
    "VaR95": Decimal("0.05"),
    "VaR99": Decimal("0.01"),
}


def zero_breach_upper_bound(n: int) -> Decimal:
    """One-sided exact binomial upper bound for zero events in n trials."""
    if n <= 0:
        raise ValueError("n must be positive")
    return Decimal("1") - ALPHA ** (Decimal("1") / Decimal(n))


def minimum_zero_breach_sample(target: Decimal) -> int:
    """Smallest n whose zero-event upper bound is no greater than target."""
    if not Decimal("0") < target < Decimal("1"):
        raise ValueError("target must lie in (0, 1)")
    n = 1
    while zero_breach_upper_bound(n) > target:
        n += 1
    return n


def build_result() -> dict:
    required = {
        label: minimum_zero_breach_sample(target)
        for label, target in TARGET_BREACH_PROBABILITIES.items()
    }
    sample_sizes = sorted(set(OBSERVED_INDEPENDENT_COUNTS) | set(required.values()))
    rows = []
    for n in sample_sizes:
        bound = zero_breach_upper_bound(n)
        rows.append(
            {
                "independent_paths": n,
                "zero_breach_upper_95_probability": format(bound, ".12f"),
                "certifies_VaR95": bound <= TARGET_BREACH_PROBABILITIES["VaR95"],
                "certifies_VaR99": bound <= TARGET_BREACH_PROBABILITIES["VaR99"],
            }
        )

    return {
        "study": "M05-annual-risk-identifiability",
        "confidence": str(CONFIDENCE),
        "method": "one-sided exact Clopper-Pearson, zero observed breaches",
        "formula": "upper=1-alpha**(1/n)",
        "assumption": (
            "The n annual paths are independent Bernoulli observations from "
            "the same fixed policy and data-generating law."
        ),
        "frozen_evidence": {
            "maximum_disjoint_source_windows": 4,
            "maximum_nonoverlapping_realized_policy_windows": 2,
            "overlapping_policy_windows_not_independent": 253,
            "complete_broad_annual_input_windows": 0,
            "missing_off_roster_mark_keys": 15002,
        },
        "minimum_independent_zero_breach_paths": required,
        "rows": rows,
        "decision": "cannot_certify",
        "limits": [
            "The calculation is a power bound, not an estimate of VaR or ES.",
            "The independence assumption is favourable and is not established.",
            "Expected shortfall is not distribution-free identifiable here.",
            "The 253 overlapping windows must not be counted as independent.",
        ],
    }


def verify(result: dict) -> None:
    assert result["decision"] == "cannot_certify"
    assert result["minimum_independent_zero_breach_paths"] == {
        "VaR95": 59,
        "VaR99": 299,
    }
    by_n = {row["independent_paths"]: row for row in result["rows"]}
    assert set(by_n) == {2, 4, 59, 299}
    assert by_n[2]["zero_breach_upper_95_probability"] == "0.776393202250"
    assert by_n[4]["zero_breach_upper_95_probability"] == "0.527129195498"
    assert not by_n[4]["certifies_VaR95"]
    assert by_n[59]["certifies_VaR95"]
    assert not by_n[59]["certifies_VaR99"]
    assert by_n[299]["certifies_VaR99"]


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
