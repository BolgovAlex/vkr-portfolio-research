"""Две условные фазы и новое состояние. Только вымышленная лента R105"""

import csv
import gzip
import hashlib
import io
import json
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
CENT = 10000


def module(name, path):
    spec = spec_from_file_location(name, path)
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


base = module("test105", HQ / "r105/acceptance/demo.py")
choice = module("choice108", HQ / "r108/acceptance/decision.py")
d = choice.d
need = d.check


def check_inputs():
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        sha, name = line.split("  ")
        need(
            hashlib.sha256((HERE.parents[2] / name).read_bytes()).hexdigest() == sha,
            name,
        )


def conditions(ticket, budget):
    need(not ticket["pending"], "только NEXT")
    initial = ticket["package"]["orders"]
    old = ticket["old"]
    rows = {}
    for key in sorted(old.keys() | ticket["target"].keys()):
        sent, limit = initial.get(key, (0, None))
        rows[key] = dict(
            old=old.get(key, 0), mark=ticket["marks"][key], sent=sent, limit=limit
        )
    p = dict(opening=ticket["opening"], nav=ticket["nav_before"], rows=rows)
    need(d.reserve(p) == ticket["package"]["reserve"], "исходный резерв")
    sell = {k: q for k, (q, _) in initial.items() if q < 0}
    need(budget in ("0", "1", "2", "ALL"), "бюджет")
    cap = len(sell) if budget == "ALL" else int(budget)
    result = choice.decide(p, cap)
    action = result["action"]
    required = action["required"]
    buy = action["buys"] or {}
    need(all(0 < q <= rows[k]["sent"] for k, q in buy.items()), "разрешенные покупки")
    protected = choice.proposed(p, buy)
    if required is not None:
        need(
            len(set(required)) == len(required) <= cap and set(required) <= sell.keys(),
            "обязательные продажи",
        )
        test_limits(protected, buy, sell, required, result["guarantee"])
    else:
        need(action["status"] == "STOP" and not buy, "снятие покупок")
    return dict(
        problem=p,
        sell=sell,
        allowed=buy,
        required=required,
        action=action["status"],
        risk=result["guarantee"],
        reserve=d.reserve(protected),
    )


def test_limits(p, buy, sell, required, claim):
    # Наихудший общий запас при минимуме продаж. Для отдельной позиции
    # достаточно исключить ее собственную продажу, если она необязательна
    def margins(fill):
        return d.position(p, fill, d.prices(p, fill))

    minimum = margins(buy | {k: sell[k] for k in required})
    all_filled = buy | sell
    alternatives = [margins(all_filled)]
    for key in sell:
        if key not in required:
            alternatives.append(
                margins({k: q for k, q in all_filled.items() if k != key})
            )
    worst = min((r["s10"], r["issue"]) for r in alternatives)
    need(
        (minimum["s80"], *worst) == (claim["s80"], claim["s10"], claim["issue"])
        and min(minimum["s80"], worst[0]) >= 0,
        "сертификат",
    )


def package(rows, qty):
    orders = {k: (q, rows[k]["limit"]) for k, q in qty.items() if q}
    return dict(
        orders=orders,
        reserve=sum(q * limit * 10003 for q, limit in orders.values() if q > 0),
    )


def offers(prices, requested):
    return {k: prices.get(k) for k in requested}


def first_phase(plan, prices):
    sale = package(plan["problem"]["rows"], plan["sell"])
    result = base.execution.settle(sale, prices)
    required = plan["required"]
    if required is None:
        status = "NO_GUARANTEE"
    elif any(result["filled"].get(k) != plan["sell"][k] for k in required):
        status = "SALE_FAILED"
    else:
        status = "ADMITTED"
    return result, status


def combine(ticket, plan, offer, sales, gate):
    rows = plan["problem"]["rows"]
    qty = plan["sell"] | (plan["allowed"] if gate == "ADMITTED" else {})
    issued = package(rows, qty)
    old = ticket["old"]
    # Для post формируется отдельный учетный пакет, целевой портфель не меняем
    effective = {k: old.get(k, 0) + qty.get(k, 0) for k in ticket["selected"]}
    need(
        base.execution.prepare(old, effective, ticket["opening"], ticket["marks"])
        == issued,
        "учетная заявка",
    )
    need(
        issued["reserve"] == (plan["reserve"] if gate == "ADMITTED" else 0),
        "резерв допуска",
    )
    accounting = {**ticket, "target": effective, "package": issued}
    state, info = base.post(accounting, offer)
    need(
        sales["filled"] == {k: q for k, q in info["filled"].items() if q < 0}
        and sales["sales"] == info["sales"],
        "исполнение продаж",
    )
    need(info["status"] == "OK", "цена закрытия")
    value = d.position(
        plan["problem"], info["filled"], offers(offer["prices"], info["filled"])
    )
    need(
        value["cash"] == state["cash"]
        and value["fee"] == info["fee"]
        and value["sales"] == sum(info["sales"].values())
        and value["slippage"] == info["slippage"],
        "операции",
    )
    if gate == "ADMITTED":
        need(
            all(value[k] >= plan["risk"][k] >= 0 for k in ("s80", "s10")),
            "защита счета",
        )
    return state, info, qty, value


def execute(ticket, plan, later, known):
    need(ticket["step"] == later["step"], "дата")
    prices = offers(later["prices"], plan["sell"])
    sales, gate = first_phase(plan, prices)
    known.update(sales=sales, gate=gate)
    if gate == "ADMITTED":
        prices.update(offers(later["prices"], plan["allowed"]))
    offer = dict(
        step=later["step"], prices=prices, units=later["units"], close=later["close"]
    )
    state, info, qty, value = combine(ticket, plan, offer, sales, gate)
    return state, info, qty, value, gate, prices


def caps(old, marks, nav):
    vals = [q * marks[k] * CENT for k, q in old.items()]
    return 8 * nav - 10 * sum(vals), nav - 10 * max(vals, default=0)


def gather(before, signal, t, plan, later, result, budget):
    state, info, qty, value, gate, prices = result
    keys = dict(model=t["model"], budget=budget, step=t["step"])
    old = t["old"]
    nav = t["nav_before"]
    post = state["old"]
    earned = info["earned"]
    need(t["opening"] == before["cash"] + sum(before["claims"].values()), "касса")
    need(
        info["nav_after"]
        == value["nav"] + earned + info["revaluation"]
        == base.account.exposure(state)["nav"],
        "стоимость",
    )
    orders = []
    desired = plan["sell"] | plan["allowed"]
    req = plan["required"]
    gross = mark_value = 0
    active = set(signal["active"])
    for k, row in plan["problem"]["rows"].items():
        filled = info["filled"].get(k, 0)
        if filled:
            gross += abs(filled) * prices[k] * CENT
            mark_value += abs(filled) * row["mark"] * CENT
        orders.append(
            dict(
                **keys,
                key=k,
                active=int(k in active),
                selected=int(k in t["selected"]),
                mark=row["mark"],
                old=row["old"],
                target=t["target"].get(k, 0),
                initial=row["sent"],
                limit=row["limit"],
                required=None if req is None else int(k in req),
                conditional=desired.get(k, 0),
                sent=qty.get(k, 0),
                price=prices.get(k),
                filled=filled,
                after=post.get(k, 0),
                close=later["close"][k],
                units=later["units"][k],
                dividend=row["old"] * later["units"][k],
                sale=info["sales"].get(k, 0),
            )
        )
    need(
        sum(r["dividend"] for r in orders) == earned
        and info["fee"] * CENT == gross * 3,
        "права и комиссия",
    )
    margins = {}
    for stage, (g, h) in [
        ("old", caps(old, t["marks"], nav)),
        ("before_rights", (value["s80"], value["s10"])),
        ("trade", caps(post, t["marks"], value["nav"] + earned)),
        ("close", caps(post, later["close"], info["nav_after"])),
    ]:
        margins[stage + "80"] = g
        margins[stage + "10"] = h
    row = dict(
        **keys,
        nav=nav,
        opening=t["opening"],
        initial_reserve=t["package"]["reserve"],
        conditional_reserve=None if req is None else plan["reserve"],
        reserve=plan["reserve"] if gate == "ADMITTED" else 0,
        action=plan["action"],
        gate=gate,
        required=None if req is None else len(req),
        confirmed=None if req is None else sum(k in info["filled"] for k in req),
        orders=len(qty),
        fills=len(info["filled"]),
        gross=gross,
        mark_value=mark_value,
        fee=info["fee"],
        slippage=info["slippage"],
        earned=earned,
        revaluation=info["revaluation"],
        paid=info["paid"],
        sales=sum(info["sales"].values()),
        cash=state["cash"],
        claims=sum(state["claims"].values()),
        nav_after=info["nav_after"],
        guarantee80=(plan["risk"] or {}).get("s80"),
        guarantee10=(plan["risk"] or {}).get("s10"),
        **margins,
    )
    return row, orders


def line(f, row, first):
    w = csv.DictWriter(f, fieldnames=row, lineterminator="\n")
    if first:
        w.writeheader()
    w.writerow(row)


def trajectories(folder, ledger, orders):
    starts = True
    count = 0
    failures = []
    for model in "HBM":
        for budget in ("0", "1", "2", "ALL"):
            state = base.tape.initial()
            for step in range(600):
                known = dict(model=model, budget=budget, step=step)
                try:
                    signal = base.tape.signal(step)
                    ticket = base.plan(state, signal, model, "NEXT")
                    plan = conditions(ticket, budget)
                    known.update(initial=ticket["package"], condition=plan)
                    later = base.tape.outcome(step)
                    result = execute(ticket, plan, later, known)
                    row, parts = gather(
                        state, signal, ticket, plan, later, result, budget
                    )
                except (KeyError, ValueError, TypeError, ArithmeticError) as exc:
                    failures.append({**known, "error": str(exc)})
                    break
                state = result[0]
                line(ledger, row, starts)
                for part in parts:
                    line(orders, part, starts)
                    starts = False
                count += 1
    if failures:
        (folder / "stops.json").write_text(
            json.dumps(failures, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        )
        raise ValueError(f"STOP цепочек {len(failures)}")
    need(count == 7200, "длина")


def main(folder):
    check_inputs()
    folder.mkdir()
    with (
        (folder / "ledger.csv").open("x", encoding="utf-8", newline="") as ledger,
        (folder / "orders.csv.gz").open("xb") as f,
        gzip.GzipFile(filename="", fileobj=f, mode="wb", mtime=0) as gz,
        io.TextIOWrapper(gz, encoding="utf-8", newline="") as orders,
    ):
        trajectories(folder, ledger, orders)
    # Контроль открываем после фиксации всех новых цепочек
    with (HQ / "r105/acceptance/output/ledger.csv").open() as f:
        control = [r for r in csv.DictReader(f) if r["mode"] == "NEXT"]
    need(len(control) == 1800, "контроль")
    with (folder / "previous.csv").open("x", encoding="utf-8", newline="") as f:
        for i, r in enumerate(control):
            line(f, r, i == 0)
    print("MATCH TEST 12 x 600")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
