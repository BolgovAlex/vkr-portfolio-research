import argparse
import json
from fractions import Fraction
from itertools import combinations
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def interior_root(intercept, slope):
    if slope:
        fraction = -intercept / slope
        if 0 < fraction < 1:
            return fraction
    return None


def var(losses, weights, confidence):
    cumulative = Fraction(0)
    for name in sorted(losses, key=losses.__getitem__):
        cumulative += weights[name]
        if cumulative >= confidence:
            return losses[name]
    raise ValueError("Вес сценариев ниже заданного уровня VaR")


def calculate(protocol):
    cash = Fraction(protocol["cash_usd"])
    holding = protocol["initial_holding"]
    order = protocol["buy_order"]
    initial_quantity, order_quantity = holding["shares"], order["shares"]
    holding_mark = Fraction(holding["signal_price_usd"])
    buy_mark = Fraction(order["signal_price_usd"])
    limit = Fraction(order["limit_price_usd"])
    commission = order_quantity * limit * Fraction(order["commission_rate"])
    full_debit = order_quantity * limit + commission
    nav = cash + initial_quantity * holding_mark
    transition_cost = full_debit - order_quantity * buy_mark
    threshold = Fraction(protocol["loss_threshold"])
    confidence = Fraction(protocol["confidence"])
    assert nav == 10_000 and 0 <= full_debit <= cash and nav - transition_cost > 0

    scenarios = {row["name"]: row for row in protocol["scenarios"]}
    weights = {name: Fraction(row["weight"]) for name, row in scenarios.items()}
    assert sum(weights.values()) == 1 and all(weight > 0 for weight in weights.values())
    holding_prices = {
        name: Fraction(row["holding_price_usd"]) for name, row in scenarios.items()
    }
    buy_prices = {name: Fraction(row["buy_price_usd"]) for name, row in scenarios.items()}
    assert min(*holding_prices.values(), *buy_prices.values()) > 0
    initial_losses = {
        name: initial_quantity * (holding_mark - price)
        for name, price in holding_prices.items()
    }
    order_losses = {
        name: order_quantity * (buy_mark - price) for name, price in buy_prices.items()
    }
    threshold_lines = {
        name: (
            initial_losses[name] - threshold * nav,
            order_losses[name] + threshold * transition_cost,
        )
        for name in scenarios
    }

    def evaluate(fraction):
        quantity = order_quantity * fraction
        remaining_cash = cash - full_debit * fraction
        marked_nav = remaining_cash + initial_quantity * holding_mark + quantity * buy_mark
        assert remaining_cash >= 0 and marked_nav == nav - transition_cost * fraction > 0
        losses = {}
        above = []
        at_threshold = []
        for name in scenarios:
            terminal_nav = (
                remaining_cash
                + initial_quantity * holding_prices[name]
                + quantity * buy_prices[name]
            )
            losses[name] = (marked_nav - terminal_nav) / marked_nav
            numerator = initial_losses[name] + order_losses[name] * fraction
            assert losses[name] == numerator / marked_nav
            intercept, slope = threshold_lines[name]
            assert losses[name] - threshold == (intercept + slope * fraction) / marked_nav
            if losses[name] > threshold:
                above.append(name)
            if losses[name] == threshold:
                at_threshold.append(name)
        return {
            "fraction": fraction,
            "executed_shares": quantity,
            "cash_usd": remaining_cash,
            "marked_nav_usd": marked_nav,
            "losses": losses,
            "above": above,
            "at_threshold": at_threshold,
            "probability": sum((weights[name] for name in above), Fraction(0)),
            "var": var(losses, weights, confidence),
        }

    lots = [
        evaluate(Fraction(quantity, order_quantity))
        for quantity in range(order_quantity + 1)
    ]
    binary = [lots[0], lots[-1]]
    witness = lots[1]
    assert order_quantity == 2 and witness["fraction"] == Fraction(1, 2)

    breakpoints = {name: interior_root(*line) for name, line in threshold_lines.items()}
    interior = {point for point in breakpoints.values() if point is not None}
    boundaries = sorted({Fraction(0), Fraction(1)} | interior)
    threshold_checks = [evaluate(point) for point in boundaries[1:-1]]
    interval_checks = [
        evaluate((left + right) / 2)
        for left, right in zip(boundaries, boundaries[1:])
    ]
    for row in threshold_checks:
        assert row["at_threshold"]
        assert set(row["above"]).isdisjoint(row["at_threshold"])
        assert row["probability"] <= 1 - confidence
    binary_probability = max(row["probability"] for row in binary)
    assert binary_probability <= 1 - confidence < witness["probability"]

    var_points = {Fraction(0), Fraction(1)}
    for left, right in combinations(scenarios, 2):
        root = interior_root(
            initial_losses[left] - initial_losses[right],
            order_losses[left] - order_losses[right],
        )
        if root is not None:
            var_points.add(root)
    var_checks = [evaluate(point) for point in sorted(var_points)]
    binary_var = max(row["var"] for row in binary)
    continuous_var = max(row["var"] for row in var_checks)
    continuous_probability = max(
        row["probability"] for row in binary + threshold_checks + interval_checks
    )
    assert binary_var < witness["var"] == continuous_var
    assert continuous_probability == witness["probability"]
    return {
        "initial_nav_usd": nav,
        "full_commission_usd": commission,
        "full_debit_usd": full_debit,
        "full_transition_cost_usd": transition_cost,
        "threshold_lines": threshold_lines,
        "threshold_breakpoints": breakpoints,
        "whole_share_executions": lots,
        "strict_threshold_boundaries": threshold_checks,
        "open_interval_checks": interval_checks,
        "var_candidate_fractions": sorted(var_points),
        "maxima": {
            "binary": {
                "probability": binary_probability,
                "var": binary_var,
            },
            "whole_shares": {
                "probability": max(row["probability"] for row in lots),
                "var": max(row["var"] for row in lots),
            },
            "continuous": {
                "probability": continuous_probability,
                "var": continuous_var,
            },
        },
    }


def main():
    parser = argparse.ArgumentParser(description="Точный контроль частичного исполнения М05")
    parser.add_argument("--check", action="store_true", help="Сверить сохраненный расчет")
    args = parser.parse_args()
    protocol = json.loads((ROOT / "protocol.json").read_text(encoding="utf-8"))
    result = json.dumps(calculate(protocol), ensure_ascii=False, indent=2, default=str) + "\n"
    output = ROOT / "result.json"
    if args.check:
        if result != output.read_text(encoding="utf-8"):
            parser.exit(1, "Расчет отличается от result.json\n")
        print("Расчет совпал с result.json")
    else:
        output.write_text(result, encoding="utf-8")


if __name__ == "__main__":
    main()
