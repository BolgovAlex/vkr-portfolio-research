"""Сверка синтетических остатков и двух состояний права FE без перехода счета"""
from fractions import Fraction as Q
from itertools import product

from source import BOOKS, HERE, K, R34, R43, R44, SCOPE, index, rows
from staircase import require

CASES = ("MARK", "TOUCH", "NONE", "BUY_ONLY", "SELL_ONLY")
MODES = ("KEEP", "PLAN_CLOSE")
FE = ("CUSIP.337932107", "2020-02-06")


def rights_view(open_keys, paid_keys, key, action):
    require(key in open_keys and not open_keys.intersection(paid_keys), "right version")
    if action == "PRESERVE":
        return open_keys, paid_keys
    require(action == "CLOSE", "right action")
    return open_keys-{key}, paid_keys | {key}


def transfers(data, pre, accounts):
    prior = index(rows(data[R34+"results/terra_b/output/prior.csv"]), "model", "security_id", "origin")
    terms = index(rows(data[R43+"results/sol_3/output/rights.csv"]), "model", "security_id", "origin")
    events = index(rows(data[R44+"results/sol_3/output/transfers.csv"]), "model", "mode")
    require(len(prior) == len(terms) == 18 and len(events) == 9, "rights keys")
    views, audit = {}, []
    for m in BOOKS:
        account = accounts[m]
        p = pre[m,]
        rights = {(r["security_id"], r["origin"]): r for r in account["rights"]}
        paid = frozenset(tuple(r) for r in account["paid_rights"])
        require(len(rights) == len(account["rights"]) == int(p["open_rights"]) == 6 and
                len(paid) == len(account["paid_rights"]) and FE in rights, "rights count")
        for key, r in rights.items():
            a, b = prior[m, *key], terms[m, *key]
            require(all(b[k] == p[k] for k in K) and a["status_at_2020_02_28"] == "OPEN"
                    and b["actual_available"] == b["actual_credit"] == "UNKNOWN"
                    and b["action"] == ("STOP" if key == FE else "PRESERVE")
                    and a["planned_date"] == b["planned_date"] == r["planned"]
                    and Q(a["amount_usd"]) == Q(b["amount_usd"]) == Q(r["amount"]), "origin or amount")
        amount = Q(rights[FE]["amount"])
        for mode in ("STRICT", *MODES):
            t = events[m, mode]
            require(all(t[k] == p[k] for k in K) and (t["security_id"], t["origin"]) == FE
                    and t["scope"] == SCOPE and Q(t["amount_usd"]) == amount, "FE binding")
            if mode == "STRICT":
                require(t["action"] == "STOP" and t["credit_close_usd"] == "UNKNOWN", "strict transfer")
                continue
            close = mode == "PLAN_CLOSE"
            credit = amount if close else Q(0)
            require(t["action"] == ("CLOSE" if close else "PRESERVE") and Q(t["available_today_usd"]) == 0
                    and Q(t["credit_close_usd"]) == Q(t["available_next_usd"]) == credit, "credit timing")
            opened, history = rights_view(frozenset(rights), paid, FE, t["action"])
            outstanding = sum((Q(rights[k]["amount"]) for k in opened), Q(0))
            require(outstanding == Q(t["rights_after_usd"]), "remaining claims")
            views[m, mode] = (credit, outstanding, opened, history)
            audit.append(dict(model=m, mode=mode, action=t["action"], fe_usd=amount, credit_close_usd=credit,
                              available_today_delta_usd=Q(0), available_next_delta_usd=credit,
                              open_count=len(opened), paid_count=len(history), fe_open="YES" if FE in opened else "NO",
                              fe_paid="YES" if FE in history else "NO", actual_available="UNKNOWN", scope=SCOPE))
    return views, audit


def compare_pairs(data, pre, accounts, views):
    test = HERE+"inputs/"
    ledger = index(rows(data[test+"ledger.csv"]), "case", "model", "mode")
    positions = index(rows(data[test+"portfolios.csv"]), "case", "model")
    bounds = index(rows(data[test+"bounds.csv"]), "metric")
    require(set(positions) == set(product(CASES, BOOKS)) and set(ledger) ==
            set(product(CASES, BOOKS, MODES)) | {("NOT_RUN", m, "STRICT") for m in BOOKS}, "15 pairs")
    require(all(r["scope"] == SCOPE for table in (ledger, positions, bounds) for r in table.values()), "scope")
    require(all(r["submission"] == "STOP" for r in ledger.values()) and all(
            ledger["NOT_RUN", m, "STRICT"]["status"] == "STOP" and
            ledger["NOT_RUN", m, "STRICT"]["nav_usd"] == "UNKNOWN" for m in BOOKS), "strict")
    result, observed = [], {k: [] for k in (*BOOKS, "B-H", "B-M", "H-M")}
    for case, m in product(CASES, BOOKS):
        p = positions[case, m]
        nav = Q(p["nav_usd"])
        require(int(p["passed"])+int(p["rejected"]) == int(pre[m,]["nonzero"])
                and nav == Q(bounds[m,]["before_usd"])+Q(p["repricing_usd"])-Q(p["fees_usd"]), "portfolio")
        observed[m].append(nav)
        state = {}
        for mode in MODES:
            r = ledger[case, m, mode]
            credit, outstanding, opened, history = views[m, mode]
            cash, due, rights, shares = (Q(r[k+"_usd"]) for k in ("cash_close", "unsettled", "rights", "equity"))
            require(r["status"] == "CONDITIONAL" and Q(r["nav_usd"]) == nav == cash+due+rights+shares
                    and cash == Q(accounts[m]["cash"])-Q(p["buy_debit_usd"])+credit and rights == outstanding
                    and due == Q(p["sales_due_usd"]) and shares == Q(p["equity_usd"])
                    and Q(r["fees_usd"]) == Q(p["fees_usd"]), "ledger")
            state[mode] = (cash, due, rights, shares, opened, history)
        keep, plan = (state[mode] for mode in MODES)
        gap = lambda k: Q(ledger[case, m, "PLAN_CLOSE"][k])-Q(ledger[case, m, "KEEP"][k])
        require(keep[4] - plan[4] == plan[5] - keep[5] == {FE} and keep[1] == plan[1] and keep[3] == plan[3]
                and gap("nav_usd") == 0 and gap("cash_close_usd") == -gap("rights_usd")
                == views[m, "PLAN_CLOSE"][0], "transfer invariant")
        # Различие ключей достаточно для опровержения равенства, совпадение сводок его не доказывает
        result.append(dict(case=case, model=m, nav_gap_usd=gap("nav_usd"), cash_gap_usd=gap("cash_close_usd"),
                           rights_gap_usd=gap("rights_usd"), full_state_equal="NO" if keep != plan else "UNKNOWN",
                           next_orders="UNKNOWN", scope=SCOPE))
    for k in ("B-H", "B-M", "H-M"):
        observed[k] = [a-b for a, b in zip(observed[k[0]], observed[k[-1]], strict=True)]
    require(len(bounds) == len(observed), "bounds")
    for k, values in observed.items():
        r = bounds[k,]
        require(Q(r["minimum_usd"]) <= min(values) == Q(r["five_min_usd"])
                and Q(r["maximum_usd"]) >= max(values) == Q(r["five_max_usd"]), "R44 bounds "+k)
    return result
