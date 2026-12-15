"""Identify the development rows needing evidence. All rho values are conditional."""
import argparse
import csv
import gzip
import json
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

PINS = {
    "paths.json.gz": "392b61a7a54295722c022f91d16b745cd0f17deed7b2124869f664b0bd2ffccb",
    "transfer/paths.json.gz": "a0d5a7377d1cf136aa4a31bff7735b3a4487e475b0c1e0443c99a32ff8fe8e73",
    "protocol.json": "1832e3164d758b5af9d9dd8ea4a8c9a3c1a86548cab8a87e12e4ace6588f36a7",
    "transfer/protocol.json": "c1afffac6a4e55dc678c9f310c27f4cd2c50861c283b005ec6a5321cf17a6337",
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def records(root):
    folder = root / "research/algorithm_growth/annual_joint_caps"
    data = {n: (folder / n).read_bytes() for n in PINS}
    for n, value in data.items():
        check(sha256(value).hexdigest() == PINS[n], n)
    plan = json.loads(data["protocol.json"])
    runs = json.loads(gzip.decompress(data["transfer/paths.json.gz"]))
    check(set(runs) == set(json.loads(data["transfer/protocol.json"])["calendars"]), "dates")
    runs[plan["origin"]] = json.loads(gzip.decompress(data["paths.json.gz"]))
    check(Q(str(plan["commission_bps"])) == 3 and Q(plan["initial_usd"]) == 100000, "terms")
    for day, reports in sorted(runs.items()):
        check([r["mode"] for r in reports] == [0, 1, 2], day)
        for r in reports:
            for method in ("kelly", "markowitz"):
                books = r["results"]["conservative/" + method + "/20"]
                check(set(books) == set(plan["access"]), "masks")
                for mask, b in books.items():
                    key = f'{day}/{r["mode"]}/{method}/{mask}'
                    check(b["complete"] and b["marks"] == 253, key)
                    equity, nav, fee = map(Q, (b["retained_equity_usd"], b["nav_usd"], b["fees_usd"]))
                    loss = Q(b["loss_usd"])
                    check(loss + nav == 100000 and min(equity, fee) >= 0, key)
                    # No inference about actual claims is made from cash plus receivables.
                    slack = 10000 - loss - Q(26, 125) * equity  # h=20%, adverse mark error=1%
                    turnover = fee / Q(3, 10000)  # conditional on a uniform fee on both sides
                    s0 = (turnover - loss - equity + fee) / 2
                    denominator = s0 + equity - slack / 2
                    check(slack >= 0 and s0 >= 0 and denominator > 0, key)
                    yield {"key": key, "trace_sha256": b["trace_sha256"], "nav": nav, "equity": equity,
                           "nav_minus_equity": nav - equity, "slack": slack, "fee": fee,
                           "S0_conditional": s0, "rho_max_conditional": slack / denominator}


def audit(rows):
    check(len(rows) == len({r["key"] for r in rows}) == 90, "keys")
    by_hash = {}
    for row in rows:
        digest = row["trace_sha256"]
        amounts = {k: v for k, v in row.items() if k != "key"}
        check(by_hash.setdefault(digest, amounts) == amounts, "inconsistent duplicate")
    check(len(by_hash) == 85, "digest count")
    print("90 keys, 85 distinct trace digests. No full trace or receivable recovered.")
    for m in ("kelly", "markowitz"):
        worst = min((r for r in rows if "/" + m + "/" in r["key"]), key=lambda r: r["slack"])
        print(m, worst["key"], "slack", worst["slack"], "residual", worst["nav_minus_equity"])
    check(min(r["slack"] for r in rows) == Q("590.659979"), "U1")
    print("First conditional thresholds (%), no bound on actual payouts assumed:")
    for r in sorted(rows, key=lambda a: a["rho_max_conditional"])[:5]:
        print(r["key"], f'{float(100*r["rho_max_conditional"]):.6f}')
    for percent in (3, 4, 5):
        rho = Q(percent, 100)
        uncertain = set()
        for r in rows:
            amount = rho * (r["S0_conditional"] + r["equity"]) / (1 + rho / 2)
            check((amount > r["slack"]) == (rho > r["rho_max_conditional"]), "threshold")
            if amount > r["slack"]:
                uncertain.add(r["trace_sha256"])
        print(f"if rho <= {percent}%: unclassified trace digests = {len(uncertain)}")
    # Two synthetic payment timings. All decimals are exact.
    buy, sell = Q(53137), Q("36527.27")
    total, equity = Q("600.0075"), Q("8367.78")
    fee = (buy + sell) * Q(3, 10000)
    for remaining in (Q(0), Q(600)):
        cash = 100000 - buy + sell - fee + total - remaining
        nav = cash + remaining + equity
        check(nav == Q("92331.158219"), "example NAV")
        loss = 100000 - nav + Q(26, 125) * equity + remaining
        check((loss > 10000) == bool(remaining), "example crossing")
        print("synthetic: R", remaining, "loss if R is written off", f"{float(loss):.6f}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo", nargs="?", type=Path, default=Path("."))
    cli.add_argument("--csv", type=Path, help="New local file, never overwrites an earlier report")
    args = cli.parse_args()
    table = list(records(args.repo))
    audit(table)
    if args.csv:
        with args.csv.open("x", encoding="utf-8", newline="") as stream:
            out = csv.DictWriter(stream, fieldnames=list(table[0]))
            out.writeheader()
            out.writerows(sorted(table, key=lambda r: (r["rho_max_conditional"], r["key"])))
