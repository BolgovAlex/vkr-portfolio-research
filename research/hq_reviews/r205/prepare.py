"""Штабная подготовка R205. Перевод старых цен в центы без округления"""

import sys, json, argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r205 import feed as f
from r205.feed import require


def cents(x):
    require(type(x) is int and x > 0 and x % f.CENT == 0, "центовая сетка")
    return x // f.CENT


def plan(p):
    d = {k: p[k] for k in ("id", "book", "signal", "start", "reserve", "slack")}
    d["orders"] = {
        name: dict(sent=x["sent"], m=cents(x["m"]), limit=cents(x["limit"]))
        for name, x in p["positions"].items()
        if x["sent"]
    }
    require(
        d["book"] in f.BOOKS
        and d["id"] == d["book"] + "/" + d["signal"]
        and d["start"] > 0
        and d["slack"] >= 0,
        "счет",
    )
    require(
        sum(f.reserve(o, o["limit"]) for o in d["orders"].values()) == d["reserve"],
        "резерв",
    )
    return d


def reply(p, r):
    answers = {}
    require(p["orders"].keys() == r["fills"].keys(), "ключи")
    for k, o in p["orders"].items():
        a = r["fills"][k]
        q, x, fee = (a[v] for v in ("q", "price", "fee"))
        s = o["sent"]
        require(
            type(q) is int and min(s, 0) <= q <= max(s, 0) and type(fee) is int,
            "количество или комиссия",
        )
        if q:
            price = cents(x)
            require(
                q * (price - o["limit"]) <= 0 and fee == abs(q) * price * f.FEE_BP,
                "сделка",
            )
        else:
            require(x is None and fee == 0, "отказ")
            price = None
        answers[k] = dict(q=q, price=price, fee=fee)
    out = dict(id=r["id"], execution=r["execution"], fills=answers)
    f.combine(p, out)
    return out


def read(i):
    return json.loads((f.HERE.parents[2] / f.INPUTS[i]).read_text(encoding="utf-8"))


def build():
    ps = {k: plan(p) for k, p in read(0).items()}
    require(
        all(k == v["id"] for k, v in ps.items())
        and all(sum(p["book"] == m for p in ps.values()) == 12 for m in f.BOOKS),
        "планы",
    )
    raw = read(1)
    require(ps.keys() == raw.keys(), "ответы")
    rs = {k: reply(ps[k], r) for k, r in raw.items()}
    fills = [a for r in rs.values() for a in r["fills"].values()]
    require(len(fills) == 431 and sum(bool(a["q"]) for a in fills) == 409, "подачи")
    return dict(plans=ps, replies=rs)


if __name__ == "__main__":
    opt = argparse.ArgumentParser(description=__doc__)
    opt.add_argument("--write", action="store_true")
    write = opt.parse_args().write
    for name, obj in build().items():
        raw = (
            json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        ).encode()
        target = f.HERE / "shared" / (name + ".json")
        if write:
            target.write_bytes(raw)
        else:
            require(target.read_bytes() == raw, "версия " + name)
    print("MATCH R205 signal / execution")
