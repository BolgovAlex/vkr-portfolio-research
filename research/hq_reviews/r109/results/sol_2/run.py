"""Сборка сверки 12 опубликованных цепочек TEST и примеров просмотра."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


TASK = Path("research/hq_reviews/r109")
ROLE = Path(__file__).resolve().parent
BASE = "d042b073f8d306273fe76b5fc277120c8381c998"


def load(name):
    path = ROLE / f"{name}.py"
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _snapshot(plan, posted):
    return dict(quantities={key: row["quantity"] for key, row in posted["positions"].items()},
                opening=plan["opening"], cash=posted["cash"], claims=posted["claims"],
                sales=posted["sales"], earned=posted["earned"], stock=posted["stock"], nav=posted["nav_after"])


def _account_rows(shared, audit, records):
    accounts, steps = [], {}
    gates, examples = Counter(), {}
    issues = 0
    for key, plan, posted, _ in records.transitions(shared, audit):
        model, budget, step = key
        if step == 0:
            initial = plan["nav"]
        steps[key] = _snapshot(plan, posted)
        gate = posted["gate"]
        gates[gate] += 1
        issues += len(posted["issues"])
        if gate == "NO_GUARANTEE":
            examples.setdefault("no_guarantee", key)
        if gate == "ADMITTED" and posted["confirmed"] and posted["reserve"] > 0:
            examples.setdefault("admitted", key)
        if gate == "ADMITTED" and posted["reserve"] == 0:
            examples.setdefault("admitted_empty", key)
        if step == audit.LAST:
            accounts.append(dict(model=model, budget=budget, steps=step + 1, initial_nav=initial,
                                 final_nav=posted["nav_after"], final_cash=posted["cash"],
                                 final_claims=posted["claims"], final_stock=posted["stock"], links=step))
    examples["required_sale_failed"] = ("H", "1", 32)
    examples["terminal"] = ("H", "1", audit.LAST)
    return accounts, steps, dict(gates), issues, examples


def _same_assets(left, right):
    return left["quantities"] == right["quantities"]


def _different_cash_assets_same(left, right):
    return _same_assets(left, right) and left["cash"] != right["cash"]


def _different_liquid_value_assets_same(left, right):
    return _same_assets(left, right) and left["cash"] + left["claims"] != right["cash"] + right["claims"]


def _same_cash(left, right):
    return left["cash"] == right["cash"]


def _same_opening(left, right):
    return left["opening"] == right["opening"]


def _same_cash_different_claims(left, right):
    return left["cash"] == right["cash"] and left["claims"] != right["claims"]


def _same_opening_different_claims(left, right):
    return left["opening"] == right["opening"] and left["claims"] != right["claims"]


def _witness(model, left_budget, right_budget, step, left, right, case):
    return dict(case=case, model=model, left_budget=left_budget, right_budget=right_budget, step=step,
                same_quantities=int(_same_assets(left, right)),
                left_positions=len(left["quantities"]), right_positions=len(right["quantities"]),
                left_opening=left["opening"], right_opening=right["opening"], left_cash=left["cash"],
                right_cash=right["cash"], left_claims=left["claims"], right_claims=right["claims"],
                left_stock=left["stock"], right_stock=right["stock"],
                left_sales=left["sales"], right_sales=right["sales"], left_earned=left["earned"],
                right_earned=right["earned"], left_nav=left["nav"], right_nav=right["nav"])


def compare_accounts(steps, audit):
    comparisons, samples = [], []
    tests = {
        "same_quantities": _same_assets,
        "same_quantities_different_cash": _different_cash_assets_same,
        "same_quantities_different_liquid_value": _different_liquid_value_assets_same,
        "same_nonempty_quantities_different_cash": lambda left, right: (
            bool(left["quantities"]) and _different_cash_assets_same(left, right)
        ),
        "same_cash": _same_cash,
        "same_opening": _same_opening,
        "same_cash_different_claims": _same_cash_different_claims,
        "same_opening_different_claims": _same_opening_different_claims,
    }
    for model in audit.MODELS:
        for lo, hi in zip(audit.BUDGETS, audit.BUDGETS[1:]):
            counts = dict.fromkeys(tests, 0)
            for step in range(audit.LAST + 1):
                left, right = steps[model, lo, step], steps[model, hi, step]
                for label, check in tests.items():
                    if check(left, right):
                        if not counts[label] and label not in ("same_quantities", "same_cash", "same_opening"):
                            samples.append(_witness(model, lo, hi, step, left, right, label))
                        counts[label] += 1
            left, right = steps[model, lo, audit.LAST], steps[model, hi, audit.LAST]
            comparisons.append(dict(
                model=model, left_budget=lo, right_budget=hi, compared_steps=audit.LAST + 1, **counts,
                terminal_same_quantities=int(_same_assets(left, right)),
                terminal_same_quantities_different_cash=int(_different_cash_assets_same(left, right)),
                terminal_same_cash_different_claims=int(_same_cash_different_claims(left, right)),
                terminal_same_opening_different_claims=int(_same_opening_different_claims(left, right)),
                terminal_cash_delta=right["cash"] - left["cash"],
                terminal_claims_delta=right["claims"] - left["claims"],
            ))
    return comparisons, samples


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def calculate(repo):
    task = repo / TASK
    shared = task / "shared"
    audit, records = load("audit"), load("records")
    accounts, steps, gates, issues, keys = _account_rows(shared, audit, records)
    comparisons, samples = compare_accounts(steps, audit)
    views = {name: records.read_step(shared, key, audit) for name, key in keys.items()}
    for name in ("required_sale_failed", "no_guarantee", "admitted", "admitted_empty", "terminal"):
        if name not in views:
            audit.fail(f"example/{name}", "UNKNOWN")
    failure = views["required_sale_failed"]
    audit.same(failure["result"]["gate"], "SALE_FAILED", "example/H/1/32/gate")
    summary = {
        "revision": BASE, "python": "CPython 3.13", "scope": "TEST",
        "input_manifest_sha256": sha256((task / "sol_2.sha256").read_bytes()).hexdigest(),
        "market_admission": "STOP", "market_result": "UNKNOWN", "market_years_completed": 0,
        "units": {"money": "microUSD", "price": "cent", "quantity": "shares", "slack": "10 * microUSD"},
        "checks": {"chains": len(accounts), "steps": len(steps), "issue_rows": issues,
                   "links": sum(row["links"] for row in accounts), "gates": gates, "technical_stops": 0},
        "accounts": accounts, "comparisons": comparisons, "comparison_examples": samples,
        "example_keys": {name: dict(model=key[0], budget=key[1], step=key[2]) for name, key in keys.items()},
        "h_1_32": {field: failure["result"][field] for field in
                   ("cash", "sales", "earned", "claims", "stock", "nav_after", "fee", "slippage", "revaluation")},
    }
    return {"accounts": accounts, "comparisons": comparisons, "comparison_examples": samples}, summary, views


def build(repo, output):
    tables, summary, views = calculate(repo)
    section, show = load("section"), load("show")
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        write_csv(output / f"{name}.csv", rows)
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                         encoding="utf-8")
    (output / "section.md").write_text(section.render(summary, views), encoding="utf-8")
    names = ("required_sale_failed", "no_guarantee", "admitted", "admitted_empty", "terminal")
    text = "\n\n".join(show.render(views[name]).rstrip() for name in names) + "\n"
    (output / "examples.txt").write_text(text, encoding="utf-8")
    (output / "h_1_32.json").write_text(json.dumps(views[names[0]], ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
