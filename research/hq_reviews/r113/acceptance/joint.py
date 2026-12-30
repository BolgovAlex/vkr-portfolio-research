"""Общая проверка R113 на уже выпущенных таблицах и коротких вызовах TEST."""

import csv
import gzip
import importlib.util
import json
import math
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import groupby
from pathlib import Path
from unittest.mock import patch

P = Path(__file__).resolve().parents[1]
ROLES = P / "results"
MODELS = "HBM"
STEPS = range(72, 600)
CENT = 10000


def load(role, name):
    spec = importlib.util.spec_from_file_location(name, ROLES / role / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rank = load("astra", "ranking")
blocks = load("sol_1", "blocks")
app = load("sol_2", "app")
money = load("sol_3", "money")
execution = load("sol_4", "fills")


def need(test, where):
    if not test:
        raise ValueError(f"STOP {where}")


def rows(path):
    with (gzip.open if path.endswith(".gz") else open)(
        P / path, "rt", encoding="utf-8", newline=""
    ) as src:
        yield from csv.DictReader(src)


def keyed(path, part="step"):
    items = {}
    for row in rows(path):
        tag = (row["model"], int(row[part]))
        need(tag not in items, (path, tag))
        items[tag] = row
    return items


def forecasts():
    ref = keyed("results/astra/output/forecast.csv")
    selections = {}
    summary = []
    for step, stream in groupby(
        rows("shared/predict.csv.gz"), lambda r: int(r["step"])
    ):
        batch = list(stream)
        need(
            len(batch) == len({r["key"] for r in batch}) == 500
            and step not in selections,
            step,
        )
        prefix = [{k: r[k] for k in ("key", "step", "h_sum", "b")} for r in batch]
        h, b = rank.top(prefix)
        selections[step] = {"H": set(h), "M": set(h), "B": set(b)}
        fact = {r["key"]: int(r["y"]) for r in batch}
        need(
            all(
                fact[r["key"]]
                == 10000 * (int(r["close"]) - int(r["mark"])) // int(r["mark"])
                for r in batch
            ),
            step,
        )
        result = {"step": step, "overlap": len(set(h) & set(b))}
        leaves = {}
        for r in prefix:
            if r["b"] not in leaves:
                leaves[r["b"]] = Fraction(r["b"])
        for m, field in (("H", "in_h"), ("B", "in_b")):
            chosen = selections[step][m]
            need(chosen == {r["key"] for r in batch if int(r[field])}, (step, m))
            estimates = {
                r["key"]: Fraction(int(r["h_sum"]), 60) if m == "H" else leaves[r["b"]]
                for r in prefix
            }
            order = sorted(estimates, key=lambda key: (-estimates[key], key))
            need(order[:8] == (h if m == "H" else b), (step, m, "rank"))
            errors = [float(estimates[key] - fact[key]) for key in estimates]
            mae = math.fsum(map(abs, errors)) / len(errors)
            mse = math.fsum(v * v for v in errors) / len(errors)
            avg = sum(fact[k] for k in chosen) / 8
            item = ref.pop((m, step))
            need(
                int(item["n"]) == 500 and int(item["overlap"]) == result["overlap"],
                step,
            )
            for key, v in (("mae", mae), ("mse", mse), ("selected_mean", avg)):
                need(
                    math.isclose(float(item[key]), v, abs_tol=1e-10, rel_tol=1e-12),
                    (step, m, key),
                )
                result[m + "_" + key] = v
            result[m + "_tie"] = int(estimates[order[7]] == estimates[order[8]])
        summary.append(result)
    need(not ref and list(selections) == list(STEPS), "forecasts")
    return selections, summary


def previous(orders):
    return {r["key"]: int(r["old"]) for r in orders if int(r["old"])}


def chain():
    chosen, forecast = forecasts()
    ledger = keyed("shared/ledger.csv.gz")
    balances = keyed("results/sol_3/output/money.csv")
    costs = keyed("results/sol_4/output/costs.csv")
    periods = keyed("results/sol_1/output/blocks.csv", "block")
    groups = defaultdict(list)
    for r in rows("shared/orders.csv.gz"):
        groups[r["model"], int(r["step"])].append(r)
    wanted = {(m, t) for m in MODELS for t in STEPS}
    need(
        set(ledger) == set(groups) == set(balances) == set(costs) == wanted,
        "account keys",
    )
    report = {
        "forecast": {
            "steps": len(forecast),
            "B_lower_mse": sum(r["B_mse"] < r["H_mse"] for r in forecast),
            "B_lower_mse_worse_eight": sum(
                r["B_mse"] < r["H_mse"] and r["B_selected_mean"] < r["H_selected_mean"]
                for r in forecast
            ),
            "same_eight": sum(r["overlap"] == 8 for r in forecast),
        }
    }
    for model in "HB":
        for tag in ("mae", "mse", "selected_mean", "tie"):
            name = model + "_" + tag
            report["forecast"][name] = math.fsum(r[name] for r in forecast) / (
                1 if tag == "tie" else len(forecast)
            )
    for model in MODELS:
        nav = cash = 100000000000
        claims = 0
        positions = {}
        marks = {}
        stats = Counter()
        for step in STEPS:
            tag = model, step
            r = ledger[tag]
            orders = groups[tag]
            need(
                previous(orders) == positions
                and int(r["nav"]) == nav
                and int(r["opening"]) == cash + claims,
                tag,
            )
            need(
                {x["key"] for x in orders if x["selected"] == "1"}
                == chosen[step][model],
                (tag, "selected"),
            )
            need(
                all(int(x["mark"]) == marks[x["key"]] for x in orders if int(x["old"])),
                (tag, "marks"),
            )
            paid, sales, earned, cash, claims, after = money.check_step(r, orders)
            gross, mark_value, fee, slip = execution.costs(orders)
            for item, fields, values in (
                (
                    balances[tag],
                    "paid sales earned cash claims nav_after",
                    (paid, sales, earned, cash, claims, after),
                ),
                (
                    costs[tag],
                    "gross mark_value fee slippage",
                    (gross, mark_value, fee, slip),
                ),
            ):
                for k, v in zip(fields.split(), values, strict=True):
                    need(int(r[k]) == int(item[k]) == v, (tag, k))
                    stats[k] += v
            need(
                cash == int(r["opening"]) - paid >= 0 and claims == sales + earned,
                (tag, "cash"),
            )
            stats[r["gate"]] += 1
            if r["gate"] != "ADMITTED":
                need(all(int(x["sent"]) <= 0 for x in orders), (tag, "unexpected buy"))
            positions = {}
            marks = {}
            for x in orders:
                key = x["key"]
                amount = int(x["old"]) + int(x["filled"])
                need(amount == int(x["after"]) >= 0, (tag, key))
                if amount:
                    positions[key] = amount
                    marks[key] = int(x["close"])
                    if x["active"] == "0":
                        stats["inactive_kept"] += 1
                if x["active"] == "0":
                    need(int(x["target"]) == 0 and int(x["sent"]) <= 0, (tag, key))
                    stats["inactive"] += 1
            need(
                after
                == cash
                + claims
                + CENT * sum(q * marks[k] for k, q in positions.items()),
                (tag, "inventory"),
            )
            need(
                after == nav + int(r["revaluation"]) + earned - fee - slip,
                (tag, "return"),
            )
            stats["revaluation"] += int(r["revaluation"])
            nav = after
        returns = []
        turnover = []
        for i in range(44):
            part = [ledger[model, t] for t in range(72 + 12 * i, 84 + 12 * i)]
            start, end, loss, ratio = blocks.block(part)
            ref = periods.pop((model, i))
            need(
                (start, end, loss, ratio)
                == (
                    int(ref["start_nav"]),
                    int(ref["end_nav"]),
                    Fraction(ref["loss"]),
                    Fraction(ref["turnover"]),
                ),
                (model, i),
            )
            need(
                ratio
                == Fraction(
                    12 * sum(int(r["gross"]) for r in part),
                    sum(int(r["nav"]) for r in part),
                ),
                (model, i, "turnover"),
            )
            returns.append(1 - loss)
            turnover.append(ratio)
        need(math.prod(returns) == Fraction(nav, 100000000000), model)
        report[model] = {
            k: stats[k]
            for k in (
                "ADMITTED",
                "SALE_FAILED",
                "NO_GUARANTEE",
                "inactive",
                "inactive_kept",
                "gross",
                "fee",
                "slippage",
                "revaluation",
                "earned",
            )
        }
        report[model].update(
            final_nav=nav,
            ending_cash=cash,
            ending_claims=claims,
            slippage_pct=100 * stats["slippage"] / stats["mark_value"],
            avg_block_turnover_pct=float(100 * sum(turnover) / 44),
            losing_blocks=sum(x < 1 for x in returns),
            mean_worst_five_pct=float(100 * (1 - sum(sorted(returns)[:5]) / 5)),
        )
    need(not periods, "extra blocks")
    return report, forecast, ledger, groups


def examples(ledger, groups):
    state = {"step": 71, "cash": 100000000000, "marks": {}, "old": {}, "claims": {}}
    answers = []
    for t in (72, 73):
        with patch.object(
            app._engine().tape, "outcome", side_effect=AssertionError("future")
        ):
            before = app.decide(t, "H", state)
        after = app.decide(t, "H", state, execute=True)
        need(
            before == {k: after[k] for k in before} and "ledger" not in before,
            "isolation",
        )
        line = ledger["H", t]
        need(
            {k: str(v) if v is not None else "" for k, v in after["ledger"].items()}
            == line,
            (t, "ledger"),
        )
        need(
            [
                {k: str(v) if v is not None else "" for k, v in row.items()}
                for row in after["orders"]
            ]
            == groups["H", t],
            (t, "orders"),
        )
        state = after["next_state"]
        sales = sum(v for k, v in state["claims"].items() if "/S/" in k)
        rights = sum(v for k, v in state["claims"].items() if "/D/" in k)
        need(
            (sales, rights, sales + rights)
            == (int(line["sales"]), int(line["earned"]), int(line["claims"])),
            (t, "claims"),
        )
        answers.append(
            {
                "step": t,
                "before": before["nav_before"],
                "initial": len(before["initial"]),
                "reserve": before["reserve"],
                "allowed": before["allowed"],
                "gate": line["gate"],
                "cash": state["cash"],
                "sale_claims": sales,
                "dividend_claims": rights,
                "total_claims": sales + rights,
                "after": int(line["nav_after"]),
                "old": state["old"],
            }
        )
    custom = json.loads((ROLES / "sol_2/output/alternative_state.json").read_text())
    own = app.decide(302, "H", custom, execute=True)
    need(own["opening"] == 25012500000 and own["sell"]["T002"] == -4, "custom")
    need(own["opening"] != int(ledger["H", 302]["opening"]), "replay")
    answers.append(
        {
            "step": 302,
            "opening": own["opening"],
            "before": own["nav_before"],
            "after": own["ledger"]["nav_after"],
            "sale": next(x for x in own["orders"] if x["key"] == "T002"),
        }
    )
    return answers


def main(dest):
    report, forecast, ledger, groups = chain()
    report["examples"] = examples(ledger, groups)
    dest.mkdir()
    with (dest / "steps.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(forecast[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(forecast)
    (dest / "summary.json").write_text(
        json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
