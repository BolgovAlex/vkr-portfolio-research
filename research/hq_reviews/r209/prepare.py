"""Подготовить группы исполнений без оценки новых траекторий"""

import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r209 import feed as f
from r209.feed import require

ROOT = f.HERE.parents[2]


def build():
    ps, rs, days = [json.loads((ROOT / n).read_bytes()) for n in f.INPUTS]
    require(ps.keys() == rs.keys() and len(ps) == 36 and len(days) == 756, "источники")
    windows = {w: dict(change={}) for w in f.WINDOWS}
    groups = {}
    signals = {}
    nf = ns = 0
    for b in f.BOOKS:
        path = [c for c in days if c["book"] == b]
        require(
            len(path) == 252
            and all(
                x["date"] == y["previous"] and x["nav"] == y["opening"]["nav"]
                for x, y in zip(path, path[1:])
            ),
            "календарь",
        )
        for w, count in zip(f.WINDOWS, (112, 140, 252)):
            sample = [c for c in path if w == f.ALL or c["phase"] == w]
            z = windows[w]
            require(
                len(sample) == count
                and z.setdefault("start", sample[0]["previous"])
                == sample[0]["previous"]
                and z.setdefault("end", sample[-1]["date"]) == sample[-1]["date"],
                "период",
            )
            z["change"][b] = sample[-1]["nav"] - sample[0]["opening"]["nav"]
        signals[b] = []
        for c in path:
            if not c["execution_day"]:
                require(
                    not any(a["sent"] or a["q"] for a in c["assets"].values()),
                    "посторонний ответ",
                )
                continue
            signal, date = c["signal"], c["date"]
            key = b + "/" + signal
            p, r = ps.pop(key), rs.pop(key)
            require(
                p["id"] == r["id"] == key
                and r["execution"] == date
                and c["previous"] == signal
                and signal < date,
                "привязка",
            )
            require(
                (date >= f.FIRST_SCENARIO) == (c["phase"] == f.LATE), "сценарная часть"
            )
            reserve = sum(
                max(0, o["sent"]) * o["limit"] * (f.CENT + f.FEE)
                for o in p["orders"].values()
            )
            cash = c["opening"]["cash"]
            require(
                p["reserve"] == reserve
                and cash - reserve == p["slack"] >= 0
                and not c["opening"]["pending"],
                "резерв",
            )
            signals[b].append(
                dict(
                    signal=signal,
                    execution=date,
                    cash=cash,
                    reserve=reserve,
                    slack=p["slack"],
                )
            )
            require(
                p["orders"].keys()
                == r["fills"].keys()
                == {k for k, x in c["assets"].items() if x["sent"]},
                "состав",
            )
            period = [x for x in path if x["signal"] == signal]
            settlements = [x for x in period if x["settled_sales_net"]]
            sales = sum(
                -a["q"] * a["p"] - a["fee"] for a in c["assets"].values() if a["q"] < 0
            )
            require(
                len(settlements) == int(sales > 0)
                and sum(x["settled_sales_net"] for x in settlements)
                == sales
                == c["pending"],
                "продажи к расчету",
            )
            settled = settlements[0]["date"] if settlements else None
            if sales:
                require(settled > date, "срок")
            for sec, o in p["orders"].items():
                a, cost = c["assets"][sec], r["fills"][sec]
                ns += 1
                q = cost["q"]
                require(
                    q == a["q"]
                    and o["sent"] == a["sent"]
                    and cost["fee"] == a["fee"]
                    and min(0, o["sent"]) <= q <= max(0, o["sent"]),
                    "исполненное количество",
                )
                if not q:
                    require(
                        a["p"] is None and cost["price"] is None and not a["fee"],
                        "отказ",
                    )
                    continue
                nf += 1
                price = cost["price"]
                d = 1 if q > 0 else -1
                limit = o["limit"]
                require(
                    price * f.CENT == a["p"]
                    and price > 0
                    and d * (limit - price) >= 0
                    and abs(q) * price * f.FEE == a["fee"],
                    "цена",
                )
                ident = "/".join([date, sec, "BUY" if d > 0 else "SELL"])
                info = dict(
                    date=date,
                    signal=signal,
                    phase=c["phase"],
                    security=sec,
                    d=d,
                    p=price,
                    settled=settled if d < 0 else None,
                )
                g = groups.setdefault(ident, dict(info, qty={}, limits={}))
                require(
                    all(g[k] == v for k, v in info.items()) and b not in g["qty"],
                    "единая цена и срок",
                )
                g["qty"][b] = abs(q)
                g["limits"][b] = limit
                g["cap"] = min(d * (lim - price) for lim in g["limits"].values())
        require(len(signals[b]) == 12, "сигналы")
    require((ns, nf) == (431, 409) and not ps and not rs, "покрытие")
    return dict(groups=groups, signals=signals, windows=windows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    observed = build()
    data = (
        json.dumps(observed, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode()
    file = f.HERE / "shared/observed.json"
    if args.write:
        with file.open("xb") as target:
            target.write(data)
    else:
        require(file.read_bytes() == data, "общий вход")
    print("MATCH R209", len(observed["groups"]), "groups, 409 fills, 36 signals")
