"""Verify finished paired ledgers independently and write compact evidence."""

import argparse
from collections import Counter, defaultdict
from csv import DictWriter
from decimal import Decimal
from hashlib import sha256
from itertools import product
import json
from math import ceil, comb, fsum, isclose, log
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def account_rows(plan, freeze, result, originals, recovered):
    rows = []
    hashes = result["path_receipts"]
    assert [row["index"] for row in hashes] == list(range(plan["draws"]))
    for i, claim in enumerate(hashes):
        directory = recovered if claim.get("replayed") else originals
        if directory is None:
            raise ValueError("A recovered checkpoint directory is required")
        path = directory / f'{result["lock_id"]}-{i:04}.json'
        assert digest(path) == claim["sha256"]
        record = load(path)
        assert record["index"] == i and record["starts"] == freeze["draws"][i] and record["status"] == "complete"
        assert set(record["cases"]) == set(plan["equity_caps"])
        for cap, method in product(plan["equity_caps"], plan["methods"]):
            case = record["cases"][cap]["methods"][method]
            assert case["completed"] and case["stop"] is None and Decimal(case["max_independent_nav_error_usd"]) == 0
            nav = case["nav_usd"]
            assert len(nav) == 253 and nav[0] == plan["capital_usd"] and min(nav) > 0
            peak = nav[0]
            drawdown = 0.0
            for value in nav:
                peak = max(peak, value)
                drawdown = max(drawdown, 1 - value / peak)
            rows.append({"draw": i + 1, "cap": cap, "method": method,
                         "terminal_nav_usd": nav[-1], "terminal_loss_usd": plan["capital_usd"] - nav[-1],
                         "daily_marks": len(nav), "max_drawdown": drawdown, "fees_usd": case["fees_usd"],
                         "fills": case["fills"], "refusals": sum(case["refusals"].values()),
                         "daily_nav_sha256": sha256(json.dumps(nav, separators=(",", ":")).encode()).hexdigest()})
    return rows


def verify(plan, result, rows):
    groups = defaultdict(list)
    for row in rows:
        groups[f'{row["cap"]}/{row["method"]}'].append(row)
    assert set(groups) == set(result["bounds"])
    alpha = plan["alpha"]
    p_conf = 1 - (1 - plan["joint_confidence"]) / len(groups)
    n = plan["draws"]
    assert alpha**n <= 1 - p_conf and result["upper_var_rank"] == n
    assert all(len(rows) == n for rows in groups.values())
    for name, rows in groups.items():
        bound = result["bounds"][name]
        losses = sorted(row["terminal_loss_usd"] for row in rows)
        rank = ceil(alpha * n)
        mass = (1 - alpha) * n
        values = list(reversed(losses))[:ceil(mass)]
        es = fsum(value * min(1, mass - i) for i, value in enumerate(values)) / mass
        strict = sum(value > plan["loss_limit_usd"] for value in losses)
        assert losses[-1] == bound["upper_var_usd"]
        assert isclose(losses[rank - 1], bound["var_usd"], abs_tol=1e-8)
        assert isclose(es, bound["es_usd"], abs_tol=1e-8)
        assert isclose(fsum(log(row["terminal_nav_usd"] / plan["capital_usd"]) for row in rows) / n,
                       bound["mean_net_log_growth"], abs_tol=1e-10)
        assert isclose(fsum(row["max_drawdown"] for row in rows) / n, bound["mean_max_drawdown"], abs_tol=1e-10)
        assert sum(row["fills"] for row in rows) == bound["fills"]
        assert sum(row["refusals"] for row in rows) == sum(bound["refusals"].values())
        assert strict == bound["strict_exceedances"]
        assert (strict == 0) == bound["confirmed"]
        upper_probability = bound["upper_exceedance_probability"]
        if strict < n:
            probability = fsum(comb(n, i) * upper_probability**i * (1 - upper_probability)**(n - i)
                               for i in range(strict + 1))
            assert isclose(probability, 1 - p_conf, abs_tol=1e-12)
        else:
            assert upper_probability == 1.0
    assert result["joint_limit_confirmed"] == all(row["confirmed"] for row in result["bounds"].values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--original-paths", type=Path, required=True)
    parser.add_argument("--recovered-paths", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    summary = load(args.summary)
    assert summary["status"] == "complete"
    freeze = load(args.lock)
    assert sha256(json.dumps(freeze, sort_keys=True).encode()).hexdigest() == summary["lock_id"]
    protocol = ROOT / freeze["plan"]["path"]
    assert protocol.resolve().is_relative_to(ROOT) and digest(protocol) == freeze["plan"]["sha256"]
    plan = load(protocol)
    rows = account_rows(plan, freeze, summary, args.original_paths, args.recovered_paths)
    verify(plan, summary, rows)
    args.output_dir.mkdir(parents=True, exist_ok=False)
    table = args.output_dir / "annual_accounts.csv"
    with table.open("w", newline="", encoding="utf-8") as stream:
        writer = DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    compact = {k: v for k, v in summary.items() if k != "path_receipts"}
    compact["verification"] = {
        "full_path_receipts": len(summary["path_receipts"]),
        "accounts": len(rows), "daily_marks": sum(row["daily_marks"] for row in rows),
        "account_table_sha256": digest(table), "full_summary_sha256": digest(args.summary),
        "distinct_draw_sequences": len({tuple(x) for x in freeze["draws"]}),
    }
    corrections = Counter()
    for claim in summary["path_receipts"]:
        directory = args.recovered_paths if claim.get("replayed") else args.original_paths
        path = directory / f'{summary["lock_id"]}-{claim["index"]:04}.json'
        corrections.update(repair["kind"] for repair in load(path).get("numerical_repairs", ()))
    compact["verification"]["numerical_corrections"] = dict(corrections)
    (args.output_dir / "result.json").write_text(json.dumps(compact, indent=2) + "\n", encoding="utf-8")
    print(compact["verification"])


if __name__ == "__main__":
    main()
