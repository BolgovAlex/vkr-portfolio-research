"""Глубина условной оценки при бюджете ухудшения в размере комиссии."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations, product

MODELS = ("H", "B", "M")
TARIFFS = (0, 3, 5, 10, 25, 50)
QUOTE_STEPS = (0, 1, 5, 10, 25, 50, 100)
SUBSETS = tuple(subset for size in (1, 2, 3) for subset in combinations(MODELS, size))
PAIRS = tuple(combinations(MODELS, 2))
SCOPE = "PREFIX_R25_R33"
VALUATION = "CONDITIONAL_EXIT_VALUATION"


def remaining_shares(quantities, depth):
    return sum(max(qty - depth, 0) for qty in quantities)


def minimum_uniform_depth(quantities, max_beyond):
    maximum = max(quantities, default=0)
    return next(d for d in range(maximum + 1) if remaining_shares(quantities, d) <= max_beyond)


def max_beyond_shares(total, fee_micro, loss_per_share):
    return min(total, fee_micro // loss_per_share) if loss_per_share else total


def book_status(states, tariff):
    return "PRO_FORMA" if any(states[model, tariff]["status"] == "PRO_FORMA" for model in MODELS) else "FIXED"


def make_uniform_rows(books, marks, states, nominal_units):
    totals = {model: sum(books[model].values()) for model in MODELS}
    quantities = {model: tuple(books[model].values()) for model in MODELS}
    rows = []
    common_by_case = {}
    for tariff, k in product(TARIFFS, QUOTE_STEPS):
        loss_per_share = (10_000 - tariff) * k
        fees = {model: tariff * nominal_units[model] for model in MODELS}
        allowed = {
            model: max_beyond_shares(totals[model], fees[model], loss_per_share) for model in MODELS
        }
        depths = {
            model: minimum_uniform_depth(quantities[model], allowed[model]) for model in MODELS
        }
        common = max(depths.values())
        common_by_case[tariff, k] = common
        for model in MODELS:
            depth = depths[model]
            size = quantities[model]
            beyond = remaining_shares(size, depth)
            common_beyond = remaining_shares(size, common)
            previous_loss = remaining_shares(size, depth - 1) * loss_per_share if depth else ""
            rows.append({
                "scope": SCOPE, "valuation": VALUATION, "model": model, "fee_bp": tariff,
                "k": k, "status": states[model, tariff]["status"], "shares": totals[model],
                "exit_fee_micro": fees[model], "max_beyond": allowed[model], "min_d": depth,
                "beyond_at_min_d": beyond, "loss_at_min_d_micro": beyond * loss_per_share,
                "loss_at_previous_d_micro": previous_loss,
                "common_d": common, "common_total_depth": common * len(marks),
                "common_beyond": common_beyond, "common_loss_micro": common_beyond * loss_per_share,
                "common_status": book_status(states, tariff),
            })
    return rows, common_by_case


def depth_layers(books, issues):
    layers = defaultdict(list)
    for issue in issues:
        quantities = {model: books[model].get(issue, 0) for model in MODELS}
        prior = 0
        for level in sorted(set(quantities.values()) - {0}):
            models = tuple(model for model in MODELS if quantities[model] >= level)
            layers[models].append((issue, level - prior))
            prior = level
    return layers


@dataclass(frozen=True)
class DepthSolution:
    depths: dict[str, int]
    lower_bound: int
    lower_bound_models: tuple[str, ...]
    required_in_subset: int
    overlap_in_subset: int
    candidates_checked: int


def minimum_shared_depth(books, issues, required):
    """Точный счет целых слоев покрытия с общими для книг глубинами."""
    issues = tuple(issues)
    layers = depth_layers(books, issues)
    capacity: dict[tuple[str, ...], int] = {
        models: sum(size for _, size in layers.get(models, ())) for models in SUBSETS
    }

    def overlap(models):
        return sum(
            max(0, len(set(models).intersection(layer)) - 1) * count
            for layer, count in capacity.items()
        )

    # Каждый выбранный уровень покрывает одну позицию плюс ограниченное число совпадений
    subset = max(SUBSETS, key=lambda group: sum(required[m] for m in group) - overlap(group))
    required_in_subset = sum(required[model] for model in subset)
    overlap_in_subset = overlap(subset)
    lower_bound = required_in_subset - overlap_in_subset

    # Тройной слой можно выбрать вместо любого менее общего слоя
    all_three = min(capacity[MODELS], max(required.values()))
    remaining = {model: max(0, required[model] - all_three) for model in MODELS}
    # При заданных количествах парных слоев остаток закрывают одиночные
    pair_caps = [
        min(capacity[pair], max(remaining[model] for model in pair)) for pair in PAIRS
    ]

    best_total = sum(capacity.values()) + 1
    best_counts = None
    checked = 0
    for pair_counts in product(*(range(cap, -1, -1) for cap in pair_caps)):
        checked += 1
        shared = dict(zip(PAIRS, pair_counts, strict=True))
        singles = {
            (model,): max(0, remaining[model] - sum(n for pair, n in shared.items() if model in pair))
            for model in MODELS
        }
        if any(n > capacity[model] for model, n in singles.items()):
            continue
        total = all_three + sum(pair_counts) + sum(singles.values())
        if total < best_total:
            best_total = total
            best_counts = {MODELS: all_three, **shared, **singles}
        if total == lower_bound:
            break

    if best_counts is None:
        raise ValueError("Недостаточно слоев для заданного покрытия")

    # Замена выбранных слоев выпуска таким же префиксом не снижает покрытие
    depths = dict.fromkeys(issues, 0)
    for models, needed in best_counts.items():
        for issue, available in layers.get(models, ()):
            take = min(needed, available)
            depths[issue] += take
            needed -= take
            if needed == 0:
                break
    return DepthSolution(depths, lower_bound, subset, required_in_subset, overlap_in_subset, checked)


def make_shared_rows(books, marks, states, nominal_units, common_by_case):
    issues = sorted(marks)
    tariff = 10
    totals = {model: sum(books[model].values()) for model in MODELS}
    fees = {model: tariff * nominal_units[model] for model in MODELS}
    depths, certificates = [], []
    for k in (10, 50):
        loss_per_share = (10_000 - tariff) * k
        requirements = {
            model: totals[model] - max_beyond_shares(totals[model], fees[model], loss_per_share)
            for model in MODELS
        }
        solution = minimum_shared_depth(books, issues, requirements)
        common = common_by_case[tariff, k]
        total_depth = sum(solution.depths.values())
        uniform_total = len(issues) * common
        coverage_upper_bound_at_one_less = total_depth - 1 + solution.overlap_in_subset if total_depth else ""
        header = {
            "scope": SCOPE, "valuation": VALUATION, "fee_bp": tariff, "k": k,
        }
        for issue, depth in solution.depths.items():
            depths.append({
                **header, "model": "ALL", "status": book_status(states, tariff),
                "security_id": issue, "d_i": depth, "uniform_d": common,
                **{f"shares_{model}": books[model].get(issue, 0) for model in MODELS},
            })
        for model in MODELS:
            covered = sum(min(qty, solution.depths[issue]) for issue, qty in books[model].items())
            beyond = totals[model] - covered
            certificates.append({
                **header, "model": model, "status": states[model, tariff]["status"],
                "required_at_mark": requirements[model], "covered_at_mark": covered, "beyond": beyond,
                "exit_fee_micro": fees[model], "loss_micro": loss_per_share * beyond,
                "lower_bound_models": "+".join(solution.lower_bound_models),
                "required_in_subset": solution.required_in_subset,
                "overlap_in_subset": solution.overlap_in_subset,
                "lower_bound": solution.lower_bound,
                "coverage_upper_bound_at_one_less_in_subset": coverage_upper_bound_at_one_less,
                "min_total_depth": total_depth, "uniform_total_depth": uniform_total,
                "saved_total_depth": uniform_total - total_depth, "candidates_checked": solution.candidates_checked,
            })
    return depths, certificates


def budget_tables(books, marks, states):
    """Глубины для заданной сетки и сертификаты общего минимума по выпускам."""
    nominal_units = {
        model: sum(qty * marks[issue] for issue, qty in books[model].items()) for model in MODELS
    }
    uniform, common_by_case = make_uniform_rows(books, marks, states, nominal_units)
    shared, certificates = make_shared_rows(books, marks, states, nominal_units, common_by_case)
    return {
        "depth_budget.csv": uniform,
        "depth_budget_issues.csv": shared,
        "depth_budget_certificate.csv": certificates,
    }
