"""Совместный расчет второго пакета R51 по неизменным итогам пяти ролей."""
import csv
from fractions import Fraction as F
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "r51"
MODELS = "HBM"


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def by(owner, table, keys):
    directory = (BASE if owner == "base" else HERE) / "inputs"
    if owner not in ("base", "hq"):
        directory = BASE / "results" / owner / "output"
    data = {}
    with (directory / (table + ".csv")).open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            key = tuple(r[k] for k in keys.split())
            require(r["scope"] == "PREFIX_R25_R33" and key not in data, table, key)
            data[key] = r
    return data


def positions():
    keys = "model security_id"
    start = by("base", "positions", keys)
    actions = by("sol_1", "actions", keys)
    trades = by("sol_2", "deals", keys)
    costs = by("sol_4", "concessions", keys)
    rights = by("sol_3", "rights", keys + " origin")
    require(actions.keys() == start.keys() and len(start) == 66, "positions")
    changed = {k for k, r in start.items() if int(r["change"])}
    require(trades.keys() == costs.keys() == changed and len(changed) == 34, "trades")
    for k, r in start.items():
        a = actions[k]
        require(all(a[t] == r[t] for t in ("active", "before", "after", "change",
                                           "fee_micro", "close_0203_cents", "close_0228_cents")), k)
        income = sum(int(t["rate_micro"]) for (m, s, date), t in rights.items()
                     if (m, s) == k and date > "2020-02-03")
        require(int(a["new_right_per_share_micro"]) == income, k, "rights")
        if k not in changed:
            continue
        b, c = trades[k], costs[k]
        require(a["change"] == b["change"] == c["signed_qty"] and
                a["fee_micro"] == b["fee_micro"] == c["fee_micro"] and
                a["terminal_gain_micro"] == b["net_effect_micro"] == c["full_minus_old_micro"]
                and income == int(b["new_rights_per_share_micro"]) ==
                int(c["new_right_micro_per_share"]), k, "trade")
    return start


def levels():
    books = by("astra", "books", "model")
    exposure = by("sol_1", "exposure", "model variant date")
    account = by("sol_2", "levels", "model variant")
    cash = by("sol_3", "cash", "model variant")
    reference = by("hq", "allocations", "model variant")
    require(len(exposure) == 18 and len(reference) == 9, "levels")
    for k, h in reference.items():
        m, v = k
        first, end = exposure[m, v, "2020-02-03"], exposure[m, v, "2020-02-28"]
        r, c = account[k], cash[k]
        require(h["before_micro"] == r["v_micro"] == c["start_v_micro"] == books[m,]["v_micro"]
                and h["fee_micro"] == r["second_fee_micro"] == c["fee_micro"] == first["fee_micro"]
                and h["equity_micro"] == first["equity_micro"] and
                int(h["before_micro"]) - int(h["fee_micro"]) == int(first["nav_micro"]), k, "start")
        require(h["end_micro"] == end["nav_micro"] == r["w_micro"] == c["plan_w_micro"] ==
                c["delayed_all_w_micro"] and end["equity_micro"] == c["equity_at_end_micro"]
                and r["new_rights_micro"] == c["new_rights_micro"], k, "end")
        if v != "OLD":
            for col in ("equity_micro", "fee_micro"):
                require(h[col] == books[m,][v.lower() + "_" + col], k, col)
    changes = by("hq", "decomposition", "target")
    paid = by("sol_3", "effects", "metric contrast model pair")
    bounds = by("sol_4", "bounds", "variant target")
    log = by("sol_2", "bridge", "pair")
    for (name,), r in changes.items():
        m, pair = (name, "") if name in MODELS else ("", name)
        for label, deal in (("exit", "EXIT-OLD"), ("active", "FULL-EXIT"), ("total", "FULL-OLD")):
            x = F(r[label + "_usd"]) * 1000000
            alt = paid["W_EFFECT", deal, m, pair]
            require(x == int(alt["base_micro"]) == int(alt["pay_delay_only_micro"]) and
                    int(alt["masks"]) == 128, name, deal)
            if label != "exit":
                require(x == int(bounds[deal.replace("-", "_MINUS_"), name]["base_micro"]), name)
            if pair:
                field = "package" if label == "total" else label
                require(x == F(log[name,][field + "_change_usd"]) * 1000000, name, field)
    return reference


def scenarios(start, ref):
    scores = by("astra", "scores", "method forecast model")
    require(len(scores) == 12, "matrix count")
    for (method, forecast, m), score in scores.items():
        source = {"boosted_market": "B", "history": "H"}[forecast]
        file = HERE.parent / "r21/results/astra/cases" / (source + "_2020-01-31/matrices.json")
        mat = json.loads(file.read_bytes())[method]["rows"]
        assets = [r for (book, _), r in start.items() if book == m and r["active"] == "1"]
        require(sorted(int(r["column_index0"]) for r in assets) == list(range(16)), m)
        factor, wins, losses = F(1), 0, 0
        for line in mat:
            def wealth(variant, field):
                x = ref[m, variant]
                return int(x["before_micro"]) - int(x["fee_micro"]) + sum(
                    int(r[field]) * int(r["close_0203_cents"]) * 10000 *
                    F(line[int(r["column_index0"])]) for r in assets)
            a, b = wealth("EXIT", "before"), wealth("FULL", "after")
            require(a > 0 and b > 0, method, forecast, m)
            wins += b > a
            losses += b < a
            factor *= b / a
        require(len(mat) == 60 and wins == int(score["positive"]) and losses == int(score["negative"])
                and 60 - wins - losses == int(score["equal"]) and
                (factor > 1) - (factor < 1) == int(score["sign"]), method, forecast, m)


if __name__ == "__main__":
    scenarios(positions(), levels())
    print("MATCH 66 positions, 34 deals, 18 closing values, 18 effects and 12 scenario signs")
