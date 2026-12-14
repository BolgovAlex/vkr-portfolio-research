"""Проверка фактических проводок по запечатанной общей книге C3."""

import argparse
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from reserve_masks_review import RUN, digest, inspect_hashes, require

D = Decimal


def audit(frozen, hashes, native):
    inspect_hashes(frozen, hashes, native)
    record = json.loads((frozen / "common-book.json").read_bytes())
    second = json.loads((frozen / "second-decision.json").read_bytes())
    first = json.loads((frozen / "first-decision.json").read_bytes())
    filled = defaultdict(list)
    rights = defaultdict(list)
    for day, name, size, price, fee in record["fills"]:
        filled[day].append((name, D(size), D(price), D(fee)))
    for row in record["dated_rights"]:
        rights[row["date"]].append(row)
    orders = {
        name: (D(size), D(limit)) for name, size, limit in first["package"]["orders"]
    }
    require(len(orders) == 40 and len(record["fills"]) == 40, "fill count")
    dates = {row["date"] for row in record["daily"]}
    require(
        len(dates) == 22 and min(dates) == "2021-06-30" and max(dates) == "2021-07-30",
        "valuation dates",
    )
    require(set(filled) == {"2021-07-01"} and set(rights) <= dates, "execution period")
    require(not record["sale_proceeds_by_release"], "sale release")
    holdings = defaultdict(D)
    pending = {}
    cash = D("100000")
    gross = fees = D(0)
    independent_values = 0
    for daily in record["daily"]:
        day = daily["date"]
        for event in rights[day]:
            name = event["security_id"]
            qty = holdings[name]
            require(qty == D(event["opening_lots"]) and qty > 0, "right lots")
            rights_value = qty * D(event["cash_per_share_usd"])
            holdings[name] *= D(event["split_ratio"])
            if rights_value:
                require((name, day) not in pending, "unique right")
                pending[name, day] = (event["payable_on"], rights_value)
        fill_closes = {}
        for name, size, price, fee in filled[day]:
            require(name not in fill_closes, "unique fill")
            submitted, limit = orders[name]
            require(size == submitted > 0 and price <= limit, "order fill and limit")
            raw_cost = size * price
            require(raw_cost * D("0.0003") == fee, "fee")
            cash -= raw_cost + fee
            gross += raw_cost
            fees += fee
            holdings[name] += size
            fill_closes[name] = price
        for key in [key for key, (due, _) in pending.items() if due <= day]:
            cash += pending.pop(key)[1]
        rights_amount = sum((value for _, value in pending.values()), D(0))
        valuation = D(daily["marked_positions_usd"])
        nominal_closes = None
        if not holdings:
            nominal_closes = {}
        elif day == "2021-07-01":
            nominal_closes = fill_closes
        elif day == "2021-07-30":
            nominal_closes = {
                key: D(second["signal"]["prices"][key]) for key in holdings
            }
        if nominal_closes is not None:
            valuation = sum(
                (q * nominal_closes[key] for key, q in holdings.items()), D(0)
            )
            require(valuation == D(daily["marked_positions_usd"]), "holdings marks")
            independent_values += 1
        require(cash == D(daily["settled_cash_usd"]), "day cash")
        require(D(daily["unsettled_sales_usd"]) == 0, "day sales")
        require(rights_amount == D(daily["dividend_receivables_usd"]), "day rights")
        require(cash + rights_amount + valuation == D(daily["nav_usd"]), "day NAV")
    require(len(pending) == 9 and len(holdings) == 40, "ending counts")
    require(
        pending
        == {
            (row["security_id"], row["ex_date"]): (
                row["payable_on"],
                D(row["receivable_usd"]),
            )
            for row in record["open_dividends"]
        },
        "ending rights",
    )
    require(
        dict(holdings)
        == {key: D(lots) for key, lots in second["signal"]["held"].items()},
        "ending holdings",
    )
    require(cash == D(second["signal"]["cash"]), "ending signal cash")
    require(
        cash + rights_amount + valuation == D(second["signal"]["nav"]),
        "ending signal NAV",
    )
    inspect_hashes(frozen, hashes, native)
    return {
        "cash_usd": str(cash),
        "end_mark_usd": str(valuation),
        "fees_usd": str(fees),
        "gross_buys_usd": str(gross),
        "independent_mark_days": independent_values,
        "nav_usd": str(cash + rights_amount + valuation),
        "rights_usd": str(rights_amount),
        "sale_receivables_usd": "0",
        "valuations": len(dates),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--native", required=True, type=Path)
    parser.add_argument("--pins", required=True, type=Path)
    parser.add_argument("--pins-sha256", required=True)
    args = parser.parse_args()
    require(digest(args.pins) == args.pins_sha256, "external pin manifest SHA")
    pins = json.loads(args.pins.read_bytes())
    require(pins["launch_commit"] == RUN, "external pin revision")
    print(
        json.dumps(
            audit(args.frozen, pins["files_sha256"], args.native), sort_keys=True
        )
    )


if __name__ == "__main__":
    main()
