"""Штабная подготовка. Используются только открытые планы и ответы TEST"""

import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r204 import feed as f
from r184.acceptance import app as engine
from r185 import feed as saved
from r199.acceptance import app as guard


def plan(state):
    book = state["book"]
    old = book["old"]
    choice = engine.selected(state)
    ticket = choice["ticket"]
    marks = book["history"][-1]["marks"]
    target = choice["target"]
    initial = {**ticket["sells"], **ticket["buys"]}
    start = (
        book["cash"]
        + sum(book["claims"].values())
        + sum(n * marks[k] * f.CENT for k, n in old.items())
    )
    orders = {}
    for k in sorted(set(old) | set(target) | set(initial)):
        h, t = old.get(k, 0), target.get(k, 0)
        s, limit = initial.get(k, (0, None))
        orders[k] = dict(h=h, t=t, n=t - h, s=s, limit=limit, m=marks[k])
    return dict(
        model=state["model"],
        step=book["step"],
        cash=book["cash"],
        claims=book["claims"],
        start=start,
        orders=orders,
    )


def fill(x):
    return dict(q=x["qty"], price=x["price"], fee=x["fee"], net=x["net"])


def queue(state, p, key, protected):
    sales = state["sales"]
    base = sales["guard"]["buys"]
    admitted = base if protected is None else protected["ticket"]["orders"]
    ok = {}
    for k, o in p["orders"].items():
        if o["s"] < 0:
            ok[k] = dict(g=o["s"], a=o["s"])
        else:
            g = base.get(k, (0, None))[0]
            a = admitted.get(k, (0, None))[0]
            f.require(0 <= a <= g <= o["s"], "объем очереди")
            if a:
                f.require(admitted[k][1] == o["limit"], "лимит")
            ok[k] = dict(g=g, a=a)
    return dict(
        queue=key,
        model=p["model"],
        protected=protected is not None,
        gate=sales["guard"]["status"],
        approved=ok,
        sales={k: fill(x) for k, x in sales["sales"].items()},
    )


def outcome(state, g, key):
    fills = dict(g["sales"])
    fills.update({k: fill(x) for k, x in state["buys"]["buys"].items()})
    for k, o in g["approved"].items():
        f.require(not o["a"] or k in fills, "пропуск исполнения")
        fills.setdefault(k, dict(q=0, price=None, fee=0, net=0))
    return dict(id=key, queue=g["queue"], fills=fills)


def ending(state, key):
    end = state["close"]
    data = end["reply"]["data"]
    final = end["result"]
    account = final["book"]
    return dict(
        id=key,
        next_step=account["step"],
        marks=data["next"]["marks"],
        credits=data["credits"],
        dividends=data["dividends"],
        cash_end=account["cash"],
        claims_end=account["claims"],
        positions=account["old"],
        nav=final["nav"],
        breach10=final["breach10"],
        breach80=final["breach80"],
    )


def build():
    ps, gs, rs, zs = {}, {}, {}, {}
    all_open = {}
    for model in f.MODELS:
        p = ps[model] = plan(saved.plan(model))
        for mode in saved.MODES:
            key = model + "/" + mode
            g = gs[key] = queue(saved.sold(model, mode), p, key, None)
            rs[key] = outcome(saved.traded(model, mode), g, key)
        state = saved.sold(model, "full")
        ctx = guard.feed.extract(state)
        sealed = guard.protect(ctx, 100, engine.digest(state))
        queue_id = model + "/guard"
        g = gs[queue_id] = queue(state, p, queue_id, sealed)
        opened = {}
        for policy in ("full", "half", "none"):
            key = queue_id if policy == "full" else queue_id + "_" + policy
            packet = guard.simulated(sealed, policy)
            reply = guard.verified_reply(ctx, sealed, packet)["reply"]
            traded = engine.advance(state, reply)
            if policy == "full":
                ref = saved.read(f.HERE.parent / "r200/shared/buys.json")[model]
                f.require(traded["buys"]["reply"] == ref, "покупки R200")
            rs[key] = outcome(traded, g, key)
            opened[key] = traded
        all_open[model] = opened
    for model, opened in all_open.items():
        for mode in saved.MODES:
            key = model + "/" + mode
            zs[key] = ending(saved.closed(model, mode), key)
        close = saved.read(f.HERE.parent / "r200/shared/close.json")[model]
        f.require(
            close["request"] == engine.digest(opened[model + "/guard"]), "закрытие R200"
        )
        for key, traded in opened.items():
            reply = dict(close, request=engine.digest(traded))
            final = engine.advance(traded, reply)
            zs[key] = ending(final, key)
    return dict(plans=ps, queues=gs, responses=rs, endings=zs)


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
            f.require(blob == out.read_bytes(), "повтор " + name)
    print("MATCH R204 TEST")
