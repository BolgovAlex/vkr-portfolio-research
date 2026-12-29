"""R98. Только проекция принятых строк архива, без вызова торговой программы"""

import csv
import sys
from collections import defaultdict
from fractions import Fraction as Q
from hashlib import sha256
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from rates import summarize

sys.path.pop(0)

HQ = HERE.parent
YEARS = ("2019", "2020", "2021")


def require(ok, *keys):
    if not ok:
        raise ValueError(keys)


def units(value, scale=1_000_000):
    v = Q(value) * scale
    require(v.denominator == 1, value, scale)
    return int(v)


def read(path):
    with (HQ / path).open(newline="", encoding="utf-8") as file:
        data = list(csv.DictReader(file))
    require(data and all(None not in r and None not in r.values() for r in data), path)
    return data


def index(records, *cols):
    rows = {tuple(r[k] for k in cols): r for r in records}
    require(len(rows) == len(records), cols, "key")
    return rows


def order(row, header):
    q = int(row["submitted_signed"])
    limit = units(row["limit_usd"], 100)
    require(
        q
        and limit > 0
        and row["side"] == ("BUY" if q > 0 else "SELL")
        and row["execution"] == header["execution"],
        header,
    )
    flags = row["recorded"], row["outcome"], row["fill_record"]
    if flags == ("1", "FILLED", "PRESENT"):
        z = int(row["filled_signed"])
        c = units(row["model_price_usd"], 100)
        require(z == q and c > 0 and (c - limit) * z <= 0, header, "fill")
        require(
            units(row["nominal_usd"]) == abs(z) * c * 10000 and units(row["fee_usd"]) == abs(z) * c * 3,
            header,
            "nominal",
        )
        status = "RECORDED"
    else:
        require(
            flags == ("0", "UNKNOWN", "ABSENT")
            and not any(row[v] for v in ("filled_signed", "model_price_usd", "nominal_usd", "fee_usd")),
            header,
            "absent",
        )
        status = "UNKNOWN"
        z = c = None
    return dict(
        **header,
        security_id=row["security_id"],
        submitted=q,
        limit_cents=limit,
        filled=z,
        price_cents=c,
        status=status,
    )


def clearing(window, net, next_signal):
    """Первая нулевая оценка после партии. Порядок внутри одной даты неизвестен"""
    if not net:
        return ("NO_RECORDED_SALE" if all(not r["sales_micro"] for r in window) else "UNKNOWN"), None
    zero = next((i for i, r in enumerate(window) if r["sales_micro"] == 0), None)
    if (
        not zero
        or any(r["sales_micro"] != net for r in window[:zero])
        or any(r["sales_micro"] for r in window[zero:])
    ):
        return "UNKNOWN", None
    date = window[zero]["date"]
    return ("CLEARED" if date < next_signal else "UNKNOWN"), date


def project():
    raw = read("r91/results/sol_4/output/submissions.csv")
    index(raw, "year", "model", "signal", "security_id")
    groups = defaultdict(list)
    for r in raw:
        groups[r["year"], r["model"], r["signal"]].append(r)
    packets = index(read("r95/shared/packets.csv"), "year", "model", "start")
    signals = index(read("r70/archive/signals.csv"), "year", "model", "signal")
    daily = index(read("r70/archive/daily.csv"), "year", "model", "date")
    annual = index([r for r in read("r94/shared/windows.csv") if r["window"] == "YEAR"], "year", "model")
    require(
        len(raw) == 1412 and len(groups) == 108 and packets.keys() == groups.keys() == signals.keys(),
        "coverage",
    )
    require(len(annual) == 9 and len(daily) == 2280, "books")
    output = {name: [] for name in ("orders", "packets", "days", "years")}
    for y, m in product(YEARS, "HBM"):
        key = y, m
        head = dict(year=y, model=m)
        win = annual[key]
        dates = sorted(t for a, b, t in daily if (a, b) == key)
        require(
            dates[0] == win["start"] == f"{int(y) - 1}-12-31"
            and dates[-1] == win["end"] == y + "-12-31"
            and len(dates) == (254 if y == "2020" else 253),
            key,
            "dates",
        )
        days = {}
        for d in dates:
            r = daily[y, m, d]
            row = dict(
                **head,
                date=d,
                nav_micro=units(r["nav_usd"]),
                cash_micro=units(r["settled_cash_usd"]),
                sales_micro=units(r["unsettled_sales_usd"]),
                rights_micro=units(r["dividend_receivables_usd"]),
                stocks_micro=units(r["marked_positions_usd"]),
            )
            require(
                row["nav_micro"] == sum(row[f + "_micro"] for f in ("cash", "sales", "rights", "stocks")),
                key,
                d,
                "balance",
            )
            days[d] = row
        output["days"].extend(days.values())
        carry = True
        months = sorted(s for a, b, s in packets if (a, b) == key)
        require(len(months) == 12 and months[0] == dates[0], key, "signals")
        block = []
        for i, s in enumerate(months, 1):
            ident = (y, m, s)
            party, signal = packets[ident], signals[ident]
            ex = party["execution"]
            end = party["end"]
            require(
                i == int(party["month"])
                and ex == dates[dates.index(s) + 1]
                and end == (months[i] if i < 12 else dates[-1]),
                ident,
                "calendar",
            )
            header = dict(**head, month=i, signal=s, execution=ex)
            trades = [order(r, header) for r in sorted(groups[ident], key=lambda r: r["security_id"])]
            output["orders"].extend(trades)
            recorded = [r for r in trades if r["status"] == "RECORDED"]
            buy = sum(r["filled"] * r["price_cents"] for r in recorded if r["filled"] > 0)
            sell = sum(-r["filled"] * r["price_cents"] for r in recorded if r["filled"] < 0)
            reserve = sum(r["submitted"] * r["limit_cents"] for r in trades if r["submitted"] > 0)
            fees = (buy + sell) * 3
            require(
                (buy, sell, reserve)
                == tuple(units(party[f + "_usd"], 100) for f in ("buy", "sell", "buy_limits")),
                ident,
                "amounts",
            )
            require(
                fees == units(party["fees_usd"])
                and len(trades) == int(party["submitted"])
                and len(recorded) == int(party["recorded"]),
                ident,
                "counts",
            )
            cash = units(signal["settled_cash_usd"])
            require(cash == units(party["signal_cash_usd"]), ident, "cash")
            carry = carry and not units(signal["unsettled_sales_usd"]) and not days[s]["sales_micro"]
            clearing_status, cleared = clearing([days[t] for t in dates if s < t <= end], sell * 9997, end)
            block.append(
                dict(
                    **header,
                    end=end,
                    submitted=len(trades),
                    recorded=len(recorded),
                    cash_micro=cash,
                    day_cash_micro=days[s]["cash_micro"],
                    reserve_micro=reserve * 10003,
                    buy_micro=buy * 10000,
                    sell_micro=sell * 10000,
                    fees_micro=fees,
                    prior_status="PASS" if carry else "UNKNOWN",
                    sale_status=clearing_status,
                    first_zero=cleared,
                )
            )
            carry = carry and clearing_status != "UNKNOWN"
        output["packets"].extend(block)
        require(
            days[dates[0]]["nav_micro"] == units(win["start_usd"]) == 100_000_000_000
            and days[dates[-1]]["nav_micro"] == units(win["end_usd"]),
            key,
        )
        for k in ("submitted", "recorded", "buy_micro", "sell_micro", "fees_micro"):
            field = {"buy_micro": "buy_usd", "sell_micro": "sell_usd", "fees_micro": "fee_usd"}.get(k)
            expected = units(win[field]) if field else int(win[k])
            require(expected == sum(r[k] for r in block), key, k)
        output["years"].append(
            dict(
                **head,
                start=dates[0],
                end=dates[-1],
                transitions=len(dates) - 1,
                nav_micro=days[dates[-1]]["nav_micro"],
                submitted=win["submitted"],
                recorded=win["recorded"],
            )
        )
    return output


def main(dest):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        require(sha256((HQ.parents[1] / name).read_bytes()).hexdigest() == digest, name)
    output = project()
    summarize(output)
    dest.mkdir()
    for name, rows in output.items():
        with (dest / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            w = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    print("R98", {k: len(v) for k, v in output.items()})


if __name__ == "__main__":
    main(Path(sys.argv[1]))
