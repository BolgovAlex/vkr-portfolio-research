"""Сверка R41 на фиксированных входах 28.02.2020, без подачи"""
from decimal import Decimal as D
from fractions import Fraction
from math import prod
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r40.joint import MODELS, SIGNAL, check, index, read, save

R40 = HQ / "r40"
R41 = HQ / "r41"
ROLES = R41 / "results"
COMBINED = index(read(R40 / "inputs/combined.csv"), "model")
LIMITS = index(read(R40 / "inputs/limits.csv"), "model", "price")


def quantities():
    raw = read(HQ / "r39/inputs/decision.csv")
    check(len(raw) == 59 and all(r["signal"] == SIGNAL for r in raw), "decision")
    chosen = index(raw, "model", "security_id")
    orders = {k:int(r["cash_limited_signed"]) for k,r in chosen.items() if int(r["cash_limited_signed"])}
    prices = index([r for r in read(R40 / "results/terra_a/output/witnesses.csv")
                    if r["side"] == "ALL" and r["witness"] == "minimum"], "model", "security_id")
    check(len(orders) == 41 and orders.keys() == prices.keys(), "41 changes")
    for key, q in orders.items():
        p = prices[key]
        check(p["signal"] == SIGNAL and int(p["quantity"]) == abs(q) and
              p["trade_side"] == ("BUY" if q > 0 else "SELL"), key, "direction")
    return prices


def shocks(out, prices):
    rows = index(read(ROLES / "sol_4/output/shocks.csv"), "model", "security_id")
    check(rows.keys() == prices.keys(), "one shock per change")
    result = []
    for key, p in sorted(prices.items()):
        model, issue = key
        r = rows[key]
        q = int(p["quantity"])
        side = p["trade_side"]
        fee = D("0.0003") if side == "BUY" else -D("0.0003")
        unit = abs(D(p["limit_usd"]) - D(p["mark_usd"])) * (1 + fee)
        cap = D(COMBINED[model,]["loss_cap_usd"])
        check(r["trade_side"] == side and q == int(r["quantity"]) and unit > 0 and
              unit == D(r["unit_loss_usd"]) and q * unit == D(r["max_loss_usd"]) and
              cap == D(r["cap_usd"]), key, "one line")
        within = min(q, int(cap // unit))
        check(D(r["last_pass_loss_usd"]) == unit * within <= cap, key, "last pass")
        if within == q:
            check(r["first_fail_shares"] == r["first_fail_loss_usd"] == "UNREACHABLE", key)
        else:
            check(int(r["first_fail_shares"]) == within + 1 and
                  D(r["first_fail_loss_usd"]) == unit * (within + 1) > cap, key, "first failure")
        result.append(dict(model=model, security_id=issue, side=side, quantity=q,
                           total_loss_usd=unit*q, within_cap_shares=within,
                           within_cap_loss_usd=unit*within, cap_usd=cap,
                           exceeds_cap="YES" if within < q else "NO", actual_slippage="UNKNOWN"))
    for m in MODELS:
        losses = sum(r["total_loss_usd"] for r in result if r["model"] == m)
        check(losses == D(LIMITS[m,"MARK"]["full_nav_usd"]) - D(LIMITS[m,"LIMIT"]["full_nav_usd"]),
              m, "difference between two full packages")
    save(out / "shocks.csv", result)
    return result


def compare(left, right, debit, nav):
    # При совпадении с границей сравниваем произведения с учетом последнего знака CSV
    x = Fraction(debit) / Fraction(nav)
    eps = Fraction(1, 2 * 10**36)
    check(len(left) == len(right) == 60 and min(left) > x + eps and min(right) > eps, "domain")
    def gap(error):
        return prod(a - x + error for a in left) - prod(b - error for b in right)
    if gap(eps) < 0:
        return "NEG"
    if gap(-eps) > 0:
        return "POS"
    return "UNKNOWN"


def cash_actions(rows):
    notices = index(read(R40 / "results/terra_b/output/notices.csv"), "model")
    archive = index(read(R41 / "inputs/cash.csv"), "model", "mode")
    current = index(rows, "model", "mode")
    check(len(current) == 9 and current.keys() == archive.keys(), "coverage FE")
    for key, r in current.items():
        m, mode = key
        n = notices[m,]
        f = archive[key]
        check(all(n[k] == r[k] for k in ("security_id", "origin", "planned_date", "session",
                                         "account_sha256", "queue_sha256")) and
              D(n["claim_usd"]) == D(r["claim_usd"]) and r["status"] == f["status"] and
              f["submission"] == "STOP", key, "binding FE")
        changes = [r[k] for k in ("claim_delta_close_usd", "credit_close_usd",
                                  "available_today_usd", "available_next_usd")]
        if mode == "STRICT":
            check(changes == ["UNKNOWN"] * 4 and r["status"] == "STOP", key)
        else:
            due = D(n["claim_usd"]) if mode == "PLAN_CLOSE" else D(0)
            check(list(map(D, changes)) == [-due, due, D(f["delta_today_usd"]), D(f["delta_next_usd"])]
                  and D(changes[2]) == 0 and D(changes[3]) == due, key, "payout")
    return current


def signs(out, shock_rows):
    results = []
    means = read(R41 / "inputs/forecasts.csv")
    curves = read(R40 / "results/astra/output/scenarios.csv")
    books = index(read(R40 / "results/astra/output/books.csv"), "portfolio")
    pairs = ("B-H", "B-M", "H-M")
    rates = index(read(ROLES / "astra/output/breakeven.csv"), "interpolation", "forecast", "pair")
    expected = {(r["interpolation"], r["forecast"], p) for r in means for p in pairs}
    check(len(rates) == 12 and rates.keys() == expected, "comparison keys")
    samples = index(curves, "interpolation", "forecast", "portfolio", "scenario")
    check(len(samples) == 720, "multipliers")
    for key in sorted(rates):
        method, forecast, pair = key
        a, b = pair.split("-")
        r = rates[key]
        def values(m):
            return [Fraction(samples[method,forecast,m,str(i)]["multiplier"]) for i in range(1,61)]
        left, right = values(a), values(b)
        nav = D(books[a,]["nav_before_usd"])
        budget = D(COMBINED[a,]["loss_cap_usd"])
        full_loss = D(LIMITS[a,"MARK"]["full_nav_usd"]) - D(LIMITS[a,"LIMIT"]["full_nav_usd"])
        def sign(loss):
            return compare(left, right, loss, nav)
        low, high = map(D, (r["lower_usd"], r["upper_usd"]))
        check(0 <= low <= high <= full_loss and high-low <= D("0.000001"), key, "root bounds")
        check(sign(low) == "POS" and sign(high) == "NEG", key, "two sides")
        def classified(loss):
            if loss <= low:
                return "POS"
            if loss >= high:
                return "NEG"
            return sign(loss)
        signs_csv = [r[k] for k in ("sign_zero", "sign_cap", "sign_limit")]
        check(r["status"] == "PASS" and signs_csv == ["1", {"POS":"1", "NEG":"-1"}.get(classified(budget)), "-1"]
              and classified(D(0)) == "POS" and classified(full_loss) == "NEG", key, "reported signs")
        book = [s for s in shock_rows if s["model"] == a]
        total = [classified(s["total_loss_usd"]) for s in book]
        bounded = [classified(s["within_cap_loss_usd"]) for s in book]
        check(all(x != "NEG" or y == "NEG" for x, y in zip(bounded, total)), key, "nested")
        results.append(dict(interpolation=method, forecast=forecast, pair=pair,
                            lower_usd=r["lower_usd"], upper_usd=r["upper_usd"], cap_usd=budget,
                            sign_cap=classified(budget), lines=len(book),
                            reversed=total.count("NEG"), reversed_with_cap=bounded.count("NEG"),
                            unknown=total.count("UNKNOWN"), unknown_with_cap=bounded.count("UNKNOWN"),
                            realized="UNKNOWN"))
    save(out / "signs.csv", results)



def cash(out):
    from research.hq_reviews.r41.results.sol_2.run import apply_actions, Refusal

    rows = read(ROLES / "sol_3/output/actions.csv")
    actions = cash_actions(rows)
    ledger = apply_actions(ROOT, rows)
    check(ledger == read(ROLES / "sol_2/output/ledger.csv"), "Sol 3 to Sol 2")
    old = index(read(R40 / "results/sol_2/output/boundary.csv"), "model")
    check(index(ledger, "model", "mode").keys() == actions.keys(), "ledger coverage")
    summary = []
    for r in ledger:
        m, mode = r["model"], r["mode"]
        f = actions[m,mode]
        initial = old[m,]
        check(r["actual_credit"] == r["actual_available"] == "UNKNOWN" and
              r["status"] == f["status"] and r["submission"] == "STOP" and
              all(D(r[k]) == D(initial[k]) for k in ("cash_before_usd", "reserve_usd", "unused_usd")),
              m, mode, "limits")
        today = r["available_after_reserve_today_usd"]
        tomorrow = r["available_after_reserve_next_usd"]
        if mode == "STRICT":
            check(today == tomorrow == r["nav_delta_usd"] == "UNKNOWN", m, mode)
        else:
            check(D(today) == D(r["unused_usd"]) and D(tomorrow)-D(today) == D(f["available_next_usd"])
                  and D(r["claim_delta_close_usd"]) == -D(r["credit_close_usd"]) == D(f["claim_delta_close_usd"])
                  and D(r["nav_delta_usd"]) == 0, m, mode, "one transfer")
        summary.append(dict(model=m, mode=mode, status=r["status"], claim_usd=r["claim_usd"],
                            unused_usd=r["unused_usd"], available_today_usd=today, available_next_usd=tomorrow,
                            nav_delta_usd=r["nav_delta_usd"], actual_available="UNKNOWN", submission="STOP"))
    for bad in (rows + rows[:1], [r for r in rows if (r["model"],r["mode"]) != ("B","PLAN_CLOSE")]):
        try:
            apply_actions(ROOT, bad)
        except Refusal as error:
            check(error.status == "STOP", "expected refusal", str(error))
        else:
            raise ValueError("invalid FE batch accepted")
    save(out / "cash.csv", summary)


def cuts(out, prices):
    results = ROLES / "sol_1/output"
    cases = index(read(results / "cuts.csv"), "case")
    keep, remove = cases["KEEP_ONE",], cases["REMOVE_ONE",]
    check(keep["status"] == "STOP" and D(keep["worst10_usd"]) < 0 and
          remove["status"] == "PASS" and D(remove["k_minus_one_watch_slack10_usd"]) < 0
          and min(D(remove["worst80_usd"]), D(remove["worst10_usd"])) >= 0, "cut bounds")
    witness = index(read(results / "witness.csv"), "case", "security_id")
    original = {r["security_id"]: int(r["cash_limited_signed"]) for r in read(HQ / "r39/inputs/decision.csv")
                if r["model"] == "B"}
    check(len(cases) == 2 and len(original) == 19 and
          witness.keys() == {(case,issue) for (case,) in cases for issue in original}, "cut rows")
    prior = index(read(R41 / "inputs/reserves.csv"), "model", "price")["B","LIMIT"]
    summary = []
    for (name,), r in sorted(cases.items()):
        released = D(0)
        removed = 0
        for issue, q in original.items():
            w = witness[name,issue]
            change = int(w["tested_signed"])
            cut = q-change
            check(w["model"] == r["model"] == "B" and w["price"] == r["price"] == "LIMIT"
                  and w["regime"] == r["regime"] == "SOLD" and w["signal"] == r["signal"] == SIGNAL
                  and q == int(w["original_signed"]) and 0 <= cut <= max(0,q)
                  and cut == int(w["removed_shares"]), name, issue, "sizing")
            freed = D(prices["B",issue]["limit_usd"]) * D("1.0003") * cut if cut else D(0)
            check(freed == D(w["released_usd"]), name, issue, "released")
            released += freed
            removed += cut
        reserve = D(prior["base_reserve_usd"]) - released
        check(reserve == D(r["reserve_usd"]) and released == D(r["released_usd"]), name, "reserve")
        if r["status"] == "PASS":
            check(int(r["lower_removed"]) == removed == int(r["upper_removed"]), "minimum")
        summary.append(dict(case=name, status=r["status"], removed_in_witness=removed,
                            reserve_usd=reserve, released_usd=released, worst10_usd=r["worst10_usd"],
                            common_removed=prior["still_removed"], common_reserve_usd=prior["sold_usd"],
                            submission="STOP"))
    save(out / "cuts.csv", summary)


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir()
    prices = quantities()
    signs(folder, shocks(folder, prices))
    cuts(folder, prices)
    cash(folder)
