"""Check the released weighted annual risks from the terminal loss receipts."""

from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path

from research.algorithm_growth.annual_joint_caps.assess import tail


RELEASE = Path(__file__).with_name("result.json")
SCOPES = {
    "selected_scale": (1, 3, 5, 10, 15, 20, 25, 30),
    "scale_at_most_20_percent": (1, 3, 30),
    "target_weights_at_most_20_percent": (1, 3, 30),
}


def verify_case(case, weights, profiles, expected_stages):
    checks = 0
    for pair, result in case["policies"].items():
        profile = profiles[pair.split("/")[0]]
        confidence = Fraction(profile["confidence"])
        threshold = Fraction(profile["loss_limit_usd"])
        books = result["scenarios"]
        assert len(books) == len(weights)
        assert all(book["complete"] and book["marks"] == 253 for book in books)
        assert all(
            Fraction(book["withholding_only_loss_usd"]) + Fraction(book["year_end_capital_tax_usd"])
            == Fraction(book["after_tax_loss_usd"])
            for book in books
        )
        assert set(result["risk"]) == expected_stages
        for stage, recorded in result["risk"].items():
            law = [
                (Fraction(book[f"{stage}_loss_usd"]), weight)
                for book, weight in zip(books, weights, strict=True)
            ]
            var, es = tail(law, confidence)
            breach = sum(weight for loss, weight in law if loss > threshold)
            assert recorded["unresolved_mass"] == "0"
            assert recorded["var_usd"] == float(var) and recorded["es_usd"] == float(es)
            assert recorded["exceedance_probability_bounds"] == [float(breach)] * 2
            assert recorded["status"] == ("passes" if breach <= 1 - confidence else "exceeds")
            checks += 1
    return checks


def main():
    published = json.loads(RELEASE.read_text(encoding="utf-8"))
    weights = tuple(Fraction(atom["weight"]) for atom in published["joint_scenarios"])
    assert len(weights) == 6 and all(weight > 0 for weight in weights) and sum(weights) == 1
    assert set(published["scopes"]) == set(SCOPES)
    direct = published["target_weight_audit"]
    assert set(direct) == {"1", "3", "30"}
    assert sum(item["signals"] for item in direct.values()) == 432
    assert sum(item["orders"] for item in direct.values()) == 4345
    assert all(
        item["accounts"] == 12
        and item["stops"] == 0
        and Decimal(item["maximum_target_sum"]) <= Decimal("0.20")
        for item in direct.values()
    )
    count = 0
    for scope, rates in SCOPES.items():
        cases = published["scopes"][scope]
        assert tuple(case["commission_bps_per_side"] for case in cases) == rates
        expected_policies = (
            {"moderate/markowitz", "moderate/kelly", "conservative/markowitz", "conservative/kelly"}
            if scope == "selected_scale"
            else {"conservative/markowitz", "conservative/kelly"}
        )
        expected_stages = {"withholding_only", "after_tax"}
        if scope == "selected_scale":
            expected_stages.add("original_tax_free")
        for case in cases:
            assert set(case["policies"]) == expected_policies
            count += verify_case(case, weights, published["profiles"], expected_stages)
    print(f"Проверено записей риска {count}")


if __name__ == "__main__":
    main()
