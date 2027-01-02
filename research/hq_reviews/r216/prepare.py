"""Входы R216 из сохраненных оценок. Датировать версии раздельно"""

from pathlib import Path
from fractions import Fraction as Q
import json, csv, argparse, sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r216 import feed as f
from r216.feed import require


def rows(i):
    with (f.ROOT / f.INPUTS[i]).open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def index(rows, names):
    d = {tuple(r[k] for k in names): r for r in rows}
    require(len(d) == len(rows), "повтор")
    return d


def history():
    data = index(rows(3), ("year", "book"))
    out = {}
    previous = "1996-12-31"
    last = {k: Q(100000) for k in f.BOOKS}
    for y in range(1997, 2022):
        key = str(y)
        scope = "STRICT" if y <= 2018 else "FLAT"
        end = data[key, "H"]["end"]
        v = out[key] = dict(start=previous, end=end, scope=scope, books={})
        for b in f.BOOKS:
            z = data[key, b]
            require(
                z["start"] == previous
                and z["end"] == end
                and end.startswith(key + "-12-")
                and z["months"] == "12"
                and z["status"] == scope,
                "границы R133",
            )
            a, r = map(Q, (z["nav_open_usd"], z["nav_usd"]))
            require(
                a == last[b]
                and r > 0
                and abs(r / a - 1 - Q(z["annual_return"])) < Q(1, 10**10),
                "множитель R133",
            )
            v["books"][b] = dict(
                open=z["nav_open_usd"],
                close=z["nav_usd"],
                substitutions=int(z["substitutions"]),
                ready=int(z["ready_months"]),
            )
            last[b] = r
        previous = end
    return out


def snapshot(day, saved, journal):
    phase = "MODEL" if day <= f.CUT else "PLAN_CLOSE_3"
    prices = {}
    books = {}
    for b in f.BOOKS:
        d = saved[b, day]
        v = journal[b, day]
        require(
            phase == d["phase"] == v["phase"] and d["signal"] == v["signal"], "фаза"
        )
        x = books[b] = {k: d[k] for k in ("cash", "rights", "pending", "equity", "nav")}
        require(
            all(
                type(n) is int and n >= 0 and n == Q(v[k + "_usd"]) * f.USD
                for k, n in x.items()
            ),
            "журнал",
        )
        require(
            x["nav"] == x["equity"] + x["cash"] + x["rights"] + x["pending"] > 0,
            "баланс",
        )
        shares = x["shares"] = {}
        for sec, z in d["assets"].items():
            l, v = z["l"], z["v"]
            require(type(l) is int and l >= 0, "позиция")
            if l:
                require(
                    type(v) is int and v > 0 and prices.setdefault(sec, v) == v,
                    "единая цена",
                )
                shares[sec] = l
        require(
            sum(prices[sec] * n for sec, n in shares.items()) == x["equity"],
            "сумма позиций",
        )
    return dict(id=day, phase=phase, prices=prices, books=books)


def prepare():
    saved = index(json.loads((f.ROOT / f.INPUTS[0]).read_bytes()), ("book", "date"))
    journal = index(rows(1), ("book", "date"))
    periods = index(rows(2), ("book", "end"))
    dates = sorted({d for _, d in periods})
    require(
        len(dates) == 12
        and dates[-1] == f.FINAL
        and f.CUT not in dates
        and len(periods) == 36,
        "календарь",
    )
    previous = f.START
    for d in dates:
        for b in f.BOOKS:
            p = periods[b, d]
            require(
                p["signal"] == previous
                and p["phase"] == journal[b, d]["phase"]
                and Q(p["end_usd"]) * f.USD == saved[b, d]["nav"],
                "период",
            )
            start = 100000 * f.USD if previous == f.START else saved[b, previous]["nav"]
            require(Q(p["start_usd"]) * f.USD == start, "начало")
        previous = d
    result = [snapshot(day, saved, journal) for day in sorted(dates + [f.CUT])]
    result[-1]["history"] = history()
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    write = p.parse_args().write
    s = prepare()
    data = (json.dumps(s, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    file = f.HERE / "shared/close.json"
    if write:
        file.write_bytes(data)
    else:
        require(file.read_bytes() == data, "общие данные")
    print(
        "MATCH R216",
        len(s),
        "closes,",
        len(s[-1]["history"]),
        "separate years, positions",
        sum(len(b["shares"]) for c in s for b in c["books"].values()),
    )
