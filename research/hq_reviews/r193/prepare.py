"""Проекция M03 R2 для разбора практического равенства без вызова решателей."""

import argparse
from decimal import Decimal as D
from fractions import Fraction as Q
import gzip
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r180 import feed as old
from r193 import feed


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def number(q):
    result = str(D(q.numerator) / D(q.denominator))
    require(Q(result) == q, "amount")
    return result


def orders(rows):
    data = {}
    for name, q, *values in rows:
        require(name not in data and Q(q) == int(q) != 0, "order key")
        data[name] = [int(q), *map(str, values)]
    return data


def extract(b):
    days = [r.date for r in b.daily]
    nav = {r.date: number(r.nav) for r in b.daily}
    signals = []
    for signal, d in sorted(b.decisions.items()):
        r = d["after_trade"]
        date = r["execution_session"]
        require(
            date == days[days.index(signal) + 1] and D(r["nav_usd"]) == D(nav[date]),
            "next session",
        )
        require(D(d["signal_nav_usd"]) == D(nav[signal]), "signal")
        submitted = orders(b.orders[signal])
        fills = orders([row[1:] for row in b.fills if row[0] == date])
        for name, (qty, price, fee) in fills.items():
            require(
                name in submitted
                and submitted[name][0] == qty
                and D(fee) == abs(qty) * D(price) * feed.FEE,
                "fill or fee",
            )
        target = d["target_weight_after_gate"]
        require(
            all(D(w) > 0 for w in target.values())
            and sum(map(D, target.values())) <= 1,
            "target",
        )
        signals.append(
            dict(
                signal=signal,
                execution=date,
                status=d["status"],
                alpha=str(d["submitted_fraction"]),
                target=target,
                weights={k: str(v) for k, v in r["weights"].items()},
                orders=submitted,
                fills=fills,
            )
        )
    require(sum(len(r["fills"]) for r in signals) == len(b.fills), "fill calendar")
    g = "3" if b.key == "H" else b.key[1:]
    raw = json.loads(
        gzip.decompress((old.ROOT / f"gamma_{g}.json.gz").read_bytes()), parse_float=D
    )
    require(D(raw["execution_fee_bps"]) == 10, "tariff")
    method = "kelly" if b.key == "H" else "markowitz"
    account = raw["rerun"]["methods"][method]["accounting_full_own_trace"]
    paid = Q(account["gross_distributions_usd"])
    end = {k: number(getattr(b.end, k)) for k in ("cash", "sales", "rights", "equity")}
    end["paid"] = number(paid)
    proceeds = sum(-Q(q) * Q(price) - Q(fee) for _, _, q, price, fee in b.fills)
    require(
        b.daily[0].cash == 100000
        and Q(feed.START) + proceeds + paid == b.end.cash + b.end.sales,
        "cash and unsettled",
    )
    return dict(nav=nav, signals=signals, end=end)


def build():
    source = {b: old.book(b) for b in feed.BOOKS}
    reference = source["H"].decisions
    for b in source.values():
        require(
            reference.keys() == b.decisions.keys()
            and all(
                v["selection_draws_sha256"] == b.decisions[d]["selection_draws_sha256"]
                for d, v in reference.items()
            ),
            "pairing",
        )
    data = {name: extract(b) for name, b in source.items()}
    return (
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    buf = build()
    if args.write:
        with feed.SHARED.open("xb") as f:
            f.write(buf)
    else:
        require(feed.SHARED.read_bytes() == buf, "version")
    print("coverage M03 R2, four books, 25 decisions each")
