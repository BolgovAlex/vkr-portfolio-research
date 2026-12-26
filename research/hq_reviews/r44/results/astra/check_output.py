"""Авторская сверка всех целых цен по выпускам через баланс в миллионных долях USD"""
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from source import HERE, R34, R42, R43, checked, digest, index, rows


def verify(ok, reason):
    if not ok:
        raise ValueError(f"STOP {reason}")


def money(value):
    scaled = Q(value)*10**6
    verify(scaled.denominator == 1, "money grid")
    return scaled.numerator


def value(metric, v):
    return v[metric] if len(metric) == 1 else v[metric[0]]-v[metric[-1]]


def leg(row, p, limit):
    if row is None:
        return 0, 0, 0, 0
    h, q = int(row["held"]), int(row["change"])
    # Для обеих сторон проверяем знак произведения, включая точное касание
    amount = q if (p-limit)*q <= 0 else 0
    stock = (h+amount)*p*10000
    paid = max(amount, 0)*p*10003
    proceeds = max(-amount, 0)*p*9997
    fee = abs(amount)*p*3
    return stock, paid, proceeds, fee


def check(root, out):
    _, data = checked(root)
    result = json.loads((out/"result.json").read_bytes())
    for name, pin in result["output_sha256"].items():
        verify(digest((out/name).read_bytes()) == pin, "hash "+name)
    verify(result["strict"] == result["submission"] == "STOP" and result["strict_price_reads"] == 0
           and result["actual_execution"] == result["actual_available"] == "UNKNOWN", "scope")

    def table(name, *keys):
        records = rows((out/(name+".csv")).read_bytes())
        verify(all(r["scope"] == "SYNTHETIC_ONLY" for r in records), name)
        return index(records, *keys)

    bounds = table("bounds", "metric")
    witnesses = table("witnesses", "metric", "edge", "security_id")
    terms = table("contributions", "metric", "security_id")
    valuations = table("valuations", "vector", "mode", "model")
    checks = table("checks", "vector", "metric")
    verify(tuple(map(len, (bounds, witnesses, terms, valuations, checks))) == (6, 228, 114, 102, 102), "rows")
    tickets = index(rows(data[R43+"inputs/tickets.csv"]), "model", "security_id")
    pre = index(rows(data[HERE+"inputs/preflight.csv"]), "model")
    controls = index(rows(data[R42+"results/sol_2/output/balances.csv"]), "model", "mode")
    domains = index(rows(data[HERE+"inputs/conditions.csv"]), "security_id")
    nav = {r["model"]: money(r["nav_usd"]) for r in rows(data[R34+"inputs/next.csv"])}
    metrics = ("H", "B", "M", "B-H", "B-M", "H-M")
    totals = {(k, e): value(k, nav) for k in metrics for e in ("MIN", "MAX")}
    vectors = {}
    for r in rows(data[HERE+"inputs/synthetic.csv"]):
        vectors.setdefault(r["case"], {})[r["security_id"]] = int(r["close_cents"])

    cells = 0
    for (sid,), cond in domains.items():
        mark, touch = int(cond["mark_cents"]), int(cond["limit_cents"])
        none = touch+(1 if cond["trade_side"] == "BUY" else -1)
        lo, hi = sorted((mark, none))
        prices = {}
        for p in range(lo, hi+1):
            delta = {}
            for m in "HBM":
                row = tickets.get((m, sid))
                stock, paid, proceeds, _ = leg(row, p, touch)
                held = int(row["held"]) if row else 0
                delta[m] = stock-paid+proceeds-held*mark*10000
            prices[p] = delta
        cells += len(prices)
        for k in metrics:
            vals = {p: value(k, delta) for p, delta in prices.items()}
            for label, p in (("mark", mark), ("touch", touch), ("none", none)):
                verify(money(terms[k, sid][label+"_delta_usd"]) == vals[p], "contribution")
            for edge, target in (("MIN", min(vals.values())), ("MAX", max(vals.values()))):
                p = int(witnesses[k, edge, sid]["close_cents"])
                verify(p in vals and vals[p] == target, f"witness {k} {sid}")
                totals[k, edge] += target
                vectors.setdefault(k+"_"+edge, {})[sid] = p

    for k in metrics:
        verify(totals[k, "MIN"] == money(bounds[k,]["minimum_usd"])
               and totals[k, "MAX"] == money(bounds[k,]["maximum_usd"]), k)
    for label, vector in vectors.items():
        verify(len(vector) == 19, "full vector")
        values = {}
        for m in "HBM":
            legs = [leg(tickets.get((m, s)), p, int(domains[s,]["limit_cents"])) for s, p in vector.items()]
            stock, paid, proceeds, fee = map(sum, zip(*legs))
            for mode in ("KEEP", "PLAN_CLOSE"):
                v = valuations[label, mode, m]
                b = controls[m, mode]
                cash = money(b["cash_after_close_usd"])-paid
                rights = money(b["rights_after_usd"])
                total = stock+cash+rights+proceeds
                verify(values.setdefault(m, total) == total and v["submission"] == "STOP"
                       and v["actual_execution"] == v["actual_available"] == "UNKNOWN", "FE or scope")
                expected = dict(paid=paid, released=money(pre[m,]["reserve_usd"])-paid, proceeds=proceeds,
                                fee=fee, cash_close=cash, rights_close=rights, equity=stock,
                                fe_transfer=money(b["rights_before_usd"])-rights,
                                nav_by_balance=total, nav_by_delta=total, residual=0)
                verify(all(money(v[f+"_usd"]) == x for f, x in expected.items()), "identity")
        for k in metrics:
            x, c = value(k, values), checks[label, k]
            verify(totals[k, "MIN"] <= x <= totals[k, "MAX"] and money(c["value_usd"]) == x
                   and money(c["above_min_usd"]) == x-totals[k, "MIN"]
                   and money(c["below_max_usd"]) == totals[k, "MAX"]-x, "range")
            for edge in ("MIN", "MAX"):
                if label == k+"_"+edge:
                    verify(x == totals[k, edge], "attainment")
    print("SYNTHETIC_ONLY PASS", cells, "issue prices,", len(vectors), "vectors,",
          len(valuations), "balances,", len(checks), "metric checks")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
