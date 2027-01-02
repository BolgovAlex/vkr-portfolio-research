"""R208. Вход для отчета из опубликованных остатков и ответов на заявки"""

import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r208 import feed as f
from r208.feed import require

ROOT = f.HERE.parents[2]


def balances(a):
    pending = sum(v["amount_micro"] for v in a["unsettled"])
    rights = sum(v["amount_micro"] for v in a["rights"])
    equity = sum(h * a["marks_cents"][sec] * f.CENT for sec, h in a["stock"].items())
    cash = a["cash_micro"]
    require(cash + pending + rights + equity == a["nav_micro"], "баланс")
    return dict(
        cash=cash, pending=pending, rights=rights, equity=equity, nav=a["nav_micro"]
    )


def prepare():
    ps, rs, zs = [json.loads((ROOT / n).read_bytes()) for n in f.INPUTS[:3]]
    require(len(ps) == 36 and ps.keys() == rs.keys() == zs.keys(), "сигналы")
    calendar = {(key, x["date"]): x for key, z in zs.items() for x in z["days"]}
    require(len(calendar) == 756, "календарь")
    journal = b"".join((ROOT / n).read_bytes() for n in f.INPUTS[3:])
    prior = {}
    marks = {}

    def mark(date, sec, price):
        if price is not None:
            require(
                type(price) is int
                and price > 0
                and marks.setdefault((date, sec), price) == price,
                "разные отметки",
            )

    result = []
    for line in journal.splitlines():
        x = json.loads(line)
        if x["kind"] != "session":
            continue
        book, date = x["model"], x["date"]
        src, y = x["request"], x["response"]
        signal = src["signal"]
        key = book + "/" + signal
        p, r = ps[key], rs[key]
        day = calendar.pop((key, date))
        before, after = src["account"], y["advance"]["account"]
        first = date == r["execution"]
        prev = before["date"]
        require(
            x["path"] == "nominal"
            and y["status"] == y["advance"]["status"] == "OK"
            and book in f.BOOKS
            and book == before["model"] == after["model"],
            "счет",
        )
        require(
            signal <= prev < date == after["date"] == src["date"]
            and first == (prev == signal)
            and day["phase"] == (f.LATE if date >= f.FIRST_SCENARIO else f.EARLY),
            "время",
        )
        if book in prior:
            require(before == prior[book], "перенос состояния")
        else:
            require(
                prev == "2019-12-31" and before["nav_micro"] == 100000 * f.USD, "начало"
            )
        prior[book] = after
        opening = balances(before)
        closing = balances(after)
        require(all(day[k] == v for k, v in closing.items()), "счет и R203")
        if first:
            require(opening["nav"] == p["start"], "содержимое сигнала")
        fills = r["fills"] if first else {}
        orders = (
            {sec: q for sec, q in p["positions"].items() if q["sent"]} if first else {}
        )
        require(orders.keys() == fills.keys(), "подачи")
        earned, paid = (y["income"][k] for k in ("earned", "paid"))
        keys = (
            set(before["stock"])
            | set(after["stock"])
            | set(fills)
            | {e["security_id"] for e in earned + paid}
        )
        assets = {}
        for sec in sorted(keys):
            h = before["stock"].get(sec, 0)
            l = after["stock"].get(sec, 0)
            m = before["marks_cents"][sec] * f.CENT if h else None
            v = after["marks_cents"][sec] * f.CENT if l else None
            q, sent, fee, price = 0, 0, 0, None
            if sec in fills:
                o, deal = orders[sec], fills[sec]
                require(
                    o["held"] == h and (m is None or m == o["m"]), "остаток на сигнале"
                )
                m, sent = o["m"], o["sent"]
                q, price, fee = deal["q"], deal["price"], deal["fee"]
                require(
                    min(0, sent) <= q <= max(0, sent)
                    and (
                        (q == 0 and price is None and not fee)
                        or (
                            q != 0
                            and price
                            and price > 0
                            and fee * 10000 == 3 * abs(q) * price
                        )
                    ),
                    "сделка",
                )
            require(h + q == l and min(h, l) >= 0 and (not (h or l) or m), "количество")
            mark(prev, sec, m)
            mark(date, sec, v)
            assets[sec] = dict(
                h=h, m=m, sent=sent, q=q, p=price, fee=fee, l=l, v=v, earned=0, paid=0
            )
        for group, field in ((earned, "earned"), (paid, "paid")):
            for e in group:
                require(
                    e["origin"] <= date and (field != "earned" or e["origin"] == date),
                    "дата права",
                )
                assets[e["security_id"]][field] += e["amount_micro"]
        require(
            sum(t["earned"] for t in assets.values()) == day["earned"]
            and sum(t["paid"] for t in assets.values()) == day["paid_net"]
            and sum(t["fee"] for t in assets.values()) == day["fee"],
            "права и комиссии",
        )
        result.append(
            dict(
                id=book + "/" + date,
                book=book,
                previous=prev,
                signal=signal,
                execution_day=first,
                opening=opening,
                assets=assets,
                accruals=earned,
                payments=paid,
                **day,
            )
        )
    require(
        not calendar
        and len(result) == 756
        and sum(x["execution_day"] for x in result) == 36
        and all(prior[b]["date"] == "2020-12-30" for b in f.BOOKS),
        "полнота",
    )
    return sorted(result, key=lambda r: (r["date"], r["book"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    rows = prepare()
    data = (
        "\n".join(
            ["["]
            + [
                json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                + ("," if i + 1 < len(rows) else "")
                for i, x in enumerate(rows)
            ]
            + ["]", ""]
        )
    ).encode()
    file = f.HERE / "shared/days.json"
    if args.write:
        with file.open("xb") as target:
            target.write(data)
    else:
        require(file.read_bytes() == data, "байты общего входа")
    print(
        "MATCH R208",
        len(rows),
        "daily accounts",
        sum(len(c["assets"]) for c in rows),
        "asset rows",
    )
