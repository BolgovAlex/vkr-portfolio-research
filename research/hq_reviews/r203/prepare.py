"""Один раз разделить открытые таблицы R179 по времени появления сведений"""

import argparse, csv, json, sys
from pathlib import Path
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r203 import feed as f
from r203.feed import require


def micros(t):
    x = Q(t) * f.USD
    require(x.denominator == 1, "точность суммы")
    return int(x)


def read(i):
    path = f.HERE.parents[2] / f.INPUTS[i]
    with path.open(newline="", encoding="utf-8") as file:
        for t in csv.DictReader(file):
            require(
                None not in t and None not in t.values() and t["book"] in f.BOOKS,
                "схема",
            )
            yield t["book"] + "/" + t["signal"], t


def build():
    ps, rs, zs = {}, {}, {}
    for k, t in read(1):
        require(k not in ps and t["signal"] < t["end"], "календарь")
        ps[k] = dict(
            id=k,
            book=t["book"],
            signal=t["signal"],
            start=micros(t["start_usd"]),
            reserve=micros(t["reserve_usd"]),
            slack=micros(t["slack_usd"]),
            positions={},
        )
        rs[k] = dict(id=k, execution=None, fills={})
        zs[k] = dict(
            id=k,
            end=t["end"],
            phase=t["phase"],
            final=micros(t["end_usd"]),
            marks={},
            days=[],
        )
        require(
            (t["end"] >= f.FIRST_SCENARIO) == (t["phase"] == "PLAN_CLOSE_3"),
            "сценарная часть",
        )
    for k, t in read(0):
        name = t["security"]
        body = ps[k]["positions"]
        require(name not in body, "повтор выпуска")
        h, n, s = (int(t[field]) for field in ("held", "target", "sent"))
        mark = micros(t["mark_usd"])
        limit = micros(t["limit_usd"]) if t["limit_usd"] else None
        require(
            mark > 0 and min(n, h) >= 0 and min(0, n - h) <= s <= max(0, n - h),
            "подача",
        )
        body[name] = dict(held=h, target=n, sent=s, m=mark, limit=limit)
        r = rs[k]
        if s:
            require(
                limit is not None
                and limit > 0
                and r["execution"] in (None, t["execution"]),
                "лимит или сессия",
            )
            r["execution"] = t["execution"]
            q = int(t["fill"])
            price = micros(t["price_usd"]) if t["price_usd"] else None
            fee = micros(t["fee_usd"])
            require(
                min(0, s) <= q <= max(0, s)
                and (
                    (not q and price is None and fee == 0)
                    or (
                        q != 0
                        and price is not None
                        and price > 0
                        and q * (price - limit) <= 0
                        and fee * 10000 == 3 * abs(q) * price
                    )
                ),
                "цена или комиссия",
            )
            r["fills"][name] = dict(q=q, price=price, fee=fee)
        else:
            require(
                not any(
                    t[key] for key in ("execution", "fill", "price_usd", "fee_usd")
                ),
                "нет подачи",
            )
            q = 0
        require(h + q == int(t["after_fill"]), "остаток")
    for k, t in read(2):
        z = zs[k]
        require(
            not micros(t["unexplained_usd"]) and not micros(t["cash_residual_usd"]),
            "невязка",
        )
        cols = "cash pending rights equity nav price_change earned fee paid_net settled_sales_net buy_debit cash_change".split()
        z["days"].append(
            dict(
                date=t["date"],
                phase=t["phase"],
                **{a: micros(t[a + "_usd"]) for a in cols},
            )
        )
    for k, z in zs.items():
        p = ps[k]
        keys = p["positions"]
        nxt = ps.get(p["book"] + "/" + z["end"], {}).get("positions", {})
        z["marks"] = {name: nxt[name]["m"] if name in nxt else None for name in keys}
        days = z["days"]
        require(
            days
            and days[0]["date"] == rs[k]["execution"]
            and days[-1]["date"] == z["end"]
            and days[-1]["nav"] == z["final"],
            "края периода",
        )
        require(
            all(a["date"] < b["date"] for a, b in zip(days, days[1:])), "порядок дат"
        )
        f.combine(p, rs[k], z)
    return dict(plans=ps, replies=rs, endings=zs)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    for name, value in build().items():
        blob = (
            json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        ).encode()
        out = f.HERE / "shared" / (name + ".json")
        if args.write:
            with out.open("xb") as file:
                file.write(blob)
        else:
            require(blob == out.read_bytes(), "повтор " + name)
    print("MATCH R203 plans replies endings")
