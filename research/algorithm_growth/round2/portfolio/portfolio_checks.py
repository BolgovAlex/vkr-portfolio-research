"""Replay two predeclared economic comparisons on pinned nominal ledgers."""

from argparse import ArgumentParser
from collections import defaultdict
from decimal import Decimal as D, localcontext
import gzip
from hashlib import sha1
import json
from pathlib import Path


def book(path, expected):
    raw = path.read_bytes()
    assert sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() == expected
    result = json.loads(gzip.decompress(raw))
    return result["pvh_cases"]["2020-03-19"] if "pvh_cases" in result else result


def snapshot(method):
    assert method["stop"] is None
    result = {}
    for row in method["daily_common"]:
        value = D(row["nav_usd"])
        components = sum(D(row[k]) for k in (
            "settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd", "marked_positions_usd"
        ))
        assert abs(components - value) <= D("1e-18") and value > 0
        result[row["date"]] = value
    assert list(result) == sorted(result) and len(result) == len(method["daily_common"])
    table = defaultdict(lambda: (D(0), D(0)))
    for day, _, shares, price, fee in method["fills_common"]:
        previous_value, previous_fee = table[day]
        table[day] = previous_value + abs(D(shares)) * D(price), previous_fee + D(fee)
    assert table.keys() <= result.keys()
    return result, table


def combine(arms, dates):
    nav = [sum(a[0][day] for a in arms) for day in dates]
    notional = [sum(a[1].get(day, (D(0), D(0)))[0] for a in arms) for day in dates[1:]]
    fees = sum(a[1].get(day, (D(0), D(0)))[1] for day in dates[1:] for a in arms)
    peak, mdd = nav[0], D(0)
    for value in nav:
        peak = max(value, peak)
        mdd = max(mdd, 1 - value / peak)
    return {"ending_nav": str(nav[-1]), "max_drawdown": float(mdd),
            "annual_log": float((nav[-1] / nav[0]).ln() * D(252) / (len(dates) - 1)),
            "turnover": float(sum(value / earlier for value, earlier in zip(notional, nav[:-1], strict=True))),
            "fee_fraction_initial_nav": float(fees / nav[0])}


def run(repository, protocol):
    outcomes = []
    with localcontext() as context:
        context.prec = 44
        for source, digest in protocol["inputs"].items():
            base = book(repository / source, digest)
            names = ("kelly", "markowitz", "markowitz_quarterly")
            actual = {k: snapshot(base["methods"][k]) for k in names}
            dates = list(actual["markowitz"][0])
            assert all(list(record[0]) == dates for record in actual.values())
            outcomes.append({
                "start": dates[0], "end": dates[-1], "marks": len(dates), "inputs": source,
                "arms": {
                    **{k: combine([actual[k], actual[k]], dates) for k in names},
                    "kelly_markowitz_split": combine([actual[k] for k in names[:2]], dates),
                },
            })
    passes, regrets = [], defaultdict(list)
    for tape in outcomes:
        arms = tape["arms"]
        monthly = arms["markowitz"]
        quarterly = arms["markowitz_quarterly"]
        change = {"turnover_reduction": 1 - quarterly["turnover"] / monthly["turnover"],
                  "drawdown_change": quarterly["max_drawdown"] - monthly["max_drawdown"],
                  "annual_log_change": quarterly["annual_log"] - monthly["annual_log"]}
        passes.append(change["turnover_reduction"] >= .20 and change["drawdown_change"] <= .05
                      and change["annual_log_change"] >= -.005)
        tape["h35_contrast"] = change
        pair = ("kelly", "markowitz")
        best = max(arms[k]["annual_log"] for k in pair)
        for variant in (*pair, "kelly_markowitz_split"):
            regrets[variant].append(best - arms[variant]["annual_log"])
    worst = {name: max(values) for name, values in regrets.items()}
    split = "kelly_markowitz_split"
    controlled = all(tape["arms"][split]["max_drawdown"] <= max(tape["arms"][name]["max_drawdown"]
                    for name in ("kelly", "markowitz")) for tape in outcomes)
    return {"tapes": outcomes, "h35_provisional_pass": all(passes), "h35_by_tape": passes,
            "h36_max_annual_log_regret": worst, "h36_bounded_drawdown": controlled,
            "h36_provisional_pass": controlled and worst[split] <= .8 * min(worst["kelly"], worst["markowitz"])}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Repository or input staging root")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    folder = Path(__file__).resolve().parent
    result = run(args.root, json.loads((folder / "protocol.json").read_text()))
    dest = folder / "result.json"
    if args.check:
        assert result == json.loads(dest.read_text())
    else:
        dest.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
