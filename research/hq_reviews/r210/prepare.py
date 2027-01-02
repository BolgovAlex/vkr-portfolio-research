"""R210. Собрать остатки 36 решений и стоимость прежних исполнений по общей сетке"""

import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r210 import feed as f
from r210.feed import require


def prepare():
    ps, days = [json.loads((f.ROOT / f.INPUTS[n]).read_bytes()) for n in (6, 8)]
    data = f.prev.load()
    observed = data["groups"]
    out = []
    for b in f.BOOKS:
        path = [c for c in days if c["book"] == b]
        for s in data["signals"][b]:
            signal = s["signal"]
            key = b + "/" + signal
            p = ps.pop(key)
            ds = [c for c in path if c["signal"] == signal]
            first = ds[0]
            require(
                first["previous"] == signal
                and first["execution_day"]
                and first["date"] == s["execution"]
                and first["opening"]["cash"] == s["cash"],
                "связь заявки и счета",
            )
            orders = p["orders"]
            buys = {k: r for k, r in orders.items() if r["sent"] > 0}
            count = sum(v["q"] != 0 for v in first["assets"].values())
            require(
                sum(r["sent"] * f.reserve_per_share(r) for r in buys.values())
                == s["reserve"]
                == s["cash"] - s["slack"],
                "резерв",
            )
            settled = [c for c in ds if c["settled_sales_net"]]
            require(
                len(settled) == int(first["pending"] > 0)
                and sum(x["settled_sales_net"] for x in settled) == first["pending"],
                "расчет продажи",
            )
            stress = {}
            for bp in f.LEVELS:
                buy = sale = pending = 0
                for g in observed.values():
                    if b not in g["qty"] or g["date"] > signal:
                        continue
                    cost = g["qty"][b] * f.prev.ticks(g, bp) * f.prev.unit(g)
                    if g["d"] > 0:
                        buy += cost
                    elif g["settled"] <= signal:
                        sale += cost
                    else:
                        pending += cost
                remaining = s["slack"] - buy - sale
                stress[str(bp)] = dict(
                    buy=buy,
                    sale=sale,
                    pending=pending,
                    remaining=remaining,
                    deficit=max(0, -remaining),
                )
            out.append(
                dict(
                    id=key,
                    book=b,
                    **s,
                    start=p["start"],
                    buys=buys,
                    submitted=len(orders),
                    filled=count,
                    rejected=len(orders) - count,
                    phase=first["phase"],
                    rights=first["opening"]["rights"],
                    pending=first["opening"]["pending"],
                    buy_debit=first["buy_debit"],
                    sale_net=first["pending"],
                    settled=settled[0]["date"] if settled else None,
                    after_buys=s["cash"] - first["buy_debit"],
                    fee=first["fee"],
                    end=ds[-1]["date"],
                    earned=sum(d["earned"] for d in ds),
                    paid=sum(d["paid_net"] for d in ds),
                    rights_end=ds[-1]["rights"],
                    end_cash=ds[-1]["cash"],
                    stress=stress,
                )
            )
    require(
        len(out) == 36
        and not ps
        and sum(x["filled"] for x in out) == 409
        and sum(x["rejected"] for x in out) == 22,
        "состав",
    )
    for pair in f.PAIRS:
        c = f.comparison(pair)
        for book in (c["left"], c["right"]):
            side = "left" if book == c["left"] else "right"
            for bp, level in c["levels"].items():
                require(
                    min(
                        x["stress"][str(bp)]["remaining"]
                        for x in out
                        if x["book"] == book
                    )
                    == int(level[side + "_slack"]),
                    "входная граница кассы",
                )
    trades, orders = f.market()
    require(
        len(trades) == 2592 and len(orders) == 360 and len(f.examples()) == 18, "срезы"
    )
    return out


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    data = (
        json.dumps(prepare(), sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    ).encode()
    file = f.HERE / "shared/packets.json"
    if args.write:
        with file.open("xb") as target:
            target.write(data)
    else:
        require(file.read_bytes() == data, "байты общего входа")
    print(
        "MATCH R210 separate sources, 36 account decisions, 18 TEST cases, 2592 book observations"
    )
