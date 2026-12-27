"""Совместная приемка R58, без запуска новых решений и торговых путей"""
import csv
from copy import deepcopy
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import interfaces as u
from interfaces import c
import march_bridge


def save(folder, name, rows):
    with (folder / (name+".csv")).open("w", newline="", encoding="utf-8") as file:
        dst = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        dst.writeheader()
        dst.writerows(rows)


def forecasts(modules, src):
    control = c.index(c.read(u.R25 / "results/astra/matrices.csv"), "signal", "method", "interp")
    rows = []
    for day in src.grid:
        active = [r["security_id"] for r in sorted(
            (v for v in src.universe[day] if v["active"] == "1"), key=lambda v: int(v["ordinal"]))]
        for m in c.MODELS:
            ans = modules.call(src.forecast(m, day))
            doc = ans["forecast"]
            kind = "boosted_market" if m == "B" else "history"
            c.require(doc["ids"] == active and list(doc["forecasts"]) == [kind]
                      and doc["last_train_exit"] < day, day, m, "FORECAST")
            c.require(all(ans["matrix_sha256"][k] == control[day,kind,k]["matrix_sha256"]
                          for k in ("once", "separate")), day, m, "MATRICES")
            rows.append(dict(model=m, signal=day, method=kind, active=len(active), scenarios=len(doc["intervals"]),
                             last_exit=doc["last_train_exit"], **ans["matrix_sha256"]))
    c.require(len(rows) == 36 and all(r["scenarios"] == 60 for r in rows), "SCOPE")
    return rows


def transfer(modules, src, model):
    a = u.march_end(model)
    signal = a["date"]
    forecast = modules.call(src.forecast(model, signal))["forecast"]
    prepared = modules.call(src.portfolio(a))
    active = set(forecast["ids"])
    exits = sorted(set(a["stock"]) - active)
    held = c.index(prepared["holdings"], "security_id")
    c.require(set(held) == {(i,) for i in active | set(exits)}, model, "COVERAGE")
    c.require(all(int(r["held_shares"]) == a["stock"].get(i,0) for (i,),r in held.items()), model, "LOTS")
    c.require(c.units(prepared["state"]["nav_usd"]) == a["nav_micro"] and
              c.units(prepared["state"]["settled_usd"]) == a["cash_micro"], model, "MONEY")
    value = sum(a["stock"][i] * a["marks_cents"][i] * 10000 for i in exits)
    return dict(model=model, signal=signal, positions=len(a["stock"]), open_rights=len(a["rights"]),
                active=len(active), candidates=len(held), forced_exits=len(exits),
                exit_value_micro=value, nav_micro=a["nav_micro"], exit_names="|".join(exits),
                authorization="NOT_GRANTED")


def rejects(reason, fn, *args):
    try:
        fn(*args)
    except c.Stop as exc:
        c.require(str(exc) == reason, "REJECTION", str(exc))
    else:
        raise c.Stop("ACCEPTED_FOREIGN_RESPONSE " + reason)


def synthetic(modules, src, model):
    a = u.march_start(model)
    targets = {r["security_id"]: dict(shares=int(r["target_shares"]), rule=r["rule_status"])
               for r in c.read(c.HQ / f"r39/attempt/verified/{model}.csv")}
    prepared = modules.call(src.portfolio(a))
    ids = modules.call(src.forecast(model, c.SIGNAL))["forecast"]["ids"]
    c.require(set(ids) | set(a["stock"]) == set(targets)
              == {r["security_id"] for r in prepared["holdings"]}, model, "TARGET_SCOPE")
    packet = modules.call(src.portfolio(a,targets))
    prior = c.initial()[model]
    known = prior["orders"]
    orders = packet["orders"]
    c.require(len(orders) == len(known) and {r["security_id"]:(r["change"], r["limit_cents"], r["required_exit"])
              for r in orders} == known, model, "PACKET")
    reserved = sum(max(q,0)*price*(10000+c.FEE) for q, price, _ in known.values())
    c.require(reserved == packet["reserve_micro"], model, "RESERVE")
    start = u.session(model, c.OPEN, c.SIGNAL, src.days, a)
    universe = src.universe[c.SIGNAL]
    coverage = [dict(signal=c.SIGNAL, date=c.OPEN, security_id=r["security_id"], event_rows="0",
                     source_observation="NO_SOURCE_ROW") for r in universe]
    actions = dict(universe=universe, coverage=coverage, events=[])
    marks = {r["security_id"]:r["mark_usd"] for r in src.marks[c.SIGNAL]}
    quotes = [dict(signal=c.SIGNAL, date=c.OPEN, security_id=i, source_rows="1",
                   source_status="conditional_nominal_vendor_close", source_close_usd=p,
                   share_factor_from_anchor="1.0", cash_failure="false", basis_failure="false",
                   unit="USD", unit_evidence="nominal_close_candidate_usd", admissible="OK",
                   admissible_close_usd=p, reason="") for i,p in marks.items()]
    settles = [r for r in c.read(u.R25 / "results/terra_b/final/settlements.csv") if r["sale_date"] == c.OPEN]
    prices = dict(closes=quotes, execution=deepcopy(quotes), settlement=settles)
    response, income, market = modules.step(start, orders, actions, prices)
    c.require(income["paid_micro"] == prior["dues"][c.FE,"2020-02-06"][1] and
              len(income["rights"]) == 5 and not income["earned_micro"], model, "FE")
    c.require(len(market["fills"]) == len(orders) and all(f["filled"] == f["change"] for f in market["fills"]),
              model, "AT_MARK")
    daily = dict(**start, op="advance", orders=orders, market=market, income=income)
    after = response["account"]
    fee = sum(abs(q)*c.units(marks[i],100)*c.FEE for i,(q,_,_) in known.items())
    spending = sum(max(q,0)*c.units(marks[i],100)*(10000+c.FEE) for i,(q,_,_) in known.items())
    receivable = sum(max(-q,0)*c.units(marks[i],100)*(10000-c.FEE) for i,(q,_,_) in known.items())
    c.require(response["price_micro"] == 0 and response["cost_micro"] == fee
              and after["nav_micro"] == a["nav_micro"] - fee and not response["unfilled_exits"]
              and after["cash_micro"] == a["cash_micro"] - spending + income["paid_micro"]
              and sum(e["amount_micro"] for e in after["unsettled"]) == receivable,
              model, "ACCOUNT")
    incomplete = deepcopy(daily)
    incomplete["market"]["fills"].pop()
    modules._invoke(incomplete, False)
    rejects("USE_STEP", modules.call, daily)
    rejects("ACTION_FIELDS", modules.step, start, orders, dict(actions, income=income), prices)
    rejects("PRICE_FIELDS", modules.step, start, orders, actions, dict(prices, market=market))
    return dict(model=model, scope="SYNTHETIC_AT_SIGNAL_MARK", rows=len(targets), orders=len(orders),
                reserve_micro=reserved, paid_micro=income["paid_micro"], pending_micro=receivable, fee_micro=fee,
                missing_fill="BLOCKED")


def join(out):
    c.pins()
    modules = u.Services()
    modules.examples()
    src = u.Inputs()
    out.mkdir()
    save(out, "balances", march_bridge.accounts())
    save(out, "forecasts", forecasts(modules, src))
    save(out, "handoff", [transfer(modules, src, m) for m in c.MODELS])
    save(out, "synthetic", [synthetic(modules, src, m) for m in c.MODELS])
    print("MATCH 5 examples, 36 dated inputs, 3 accounts, 3 isolated synthetic sessions, 9 blocked transfers, 0 searches")


if __name__ == "__main__":
    join(Path(sys.argv[1]))
