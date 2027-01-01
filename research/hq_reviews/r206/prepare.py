"""Подготовить контрольную границу только по плану, затем отдельно перенести ответы"""

from pathlib import Path
import argparse, sys, json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r205 import feed as old
from r205.results.sol_1.api import risk as package_risk
from r206 import feed as f
from r206.feed import require


def before():
    ps = old.plans()
    require(
        len(ps) == 36
        and all(sum(p["book"] == m for p in ps.values()) == 12 for m in f.BOOKS),
        "книги",
    )
    for k, p in ps.items():
        require(
            p["id"] == k
            and p["orders"]
            and set(p)
            == {"id", "book", "signal", "start", "reserve", "slack", "orders"},
            "поля плана",
        )
        p["common_bp"] = b = package_risk(p, f.LIMIT_BP)["max_budget"]
        p["budget"] = budget = f.allowance(p)
        w = 0
        for o in p["orders"].values():
            require(set(o) == {"sent", "m", "limit"}, "поля заявки")
            o["common"] = old.boundary(o, b)
            w += f.risk(o, o["common"])
        require(
            w <= budget and (b == 10000 or package_risk(p, b + 1)["worst"] > budget),
            "общий допуск",
        )
    return ps


def build():
    ps = before()
    rs = old.replies()
    require(rs.keys() == ps.keys(), "ответы")
    n = m = 0
    for k, p in ps.items():
        for row in f.lines(f.combine(p, rs[k])):
            n += 1
            if f.item(row) is not None:
                m += 1
    require(n == 431 and m == 409, "подачи и исполнения")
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
    print("MATCH R206 signal / execution")
