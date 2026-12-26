"""Условные веса при полном исполнении по отметке, без изменения счетов"""
from dataclasses import dataclass
from fractions import Fraction as Q

from inputs import R38, R39, R40, SIGNAL, require, unique

FEE = Q(3, 10000)
COVERAGE = {"H": (20, 13), "B": (19, 14), "M": (20, 14)}


@dataclass(frozen=True)
class Book:
    before: Q
    after: Q
    weights: dict


def portfolio(model, before, mark, positions, changes):
    nav = Q(before["nav_usd"])
    settled, unsettled, rights = (Q(before[k+"_usd"]) for k in ("settled", "unsettled", "rights"))
    buys = sells = old = total = Q(0)
    entries = []
    for sid in sorted(positions):
        row = positions[sid]
        qty, price = int(row["shares"]), Q(row["mark_usd"])
        delta = changes[sid]
        end = qty + delta
        require(qty >= 0 and end >= 0 and price > 0 and price*qty == Q(row["value_usd"]), sid)
        old += price * qty
        buys += price * max(0, delta)
        sells += price * max(0, -delta)
        total += price * end
        entries.append(dict(portfolio=model, security_id=sid, active=row["active"],
                            before_shares=qty, signed_change=delta, final_shares=end,
                            mark_usd=price, final_usd=price*end))

    fee = FEE * (buys + sells)
    after = nav - fee
    # В MARK комиссия отдельным полем не дана, восстанавливаем из остатков двух частей
    paid = settled - Q(mark["full_settled_usd"])
    received = Q(mark["full_unsettled_usd"]) - unsettled
    mark_before = Q(mark["full_nav_usd"]) + (paid - buys) + (sells - received)
    require(old == Q(before["equity_usd"]) and old + settled + unsettled + rights == nav
            and nav == mark_before and Q(mark["rights_usd"]) == rights, "initial NAV")
    require(paid - buys == buys*FEE and sells - received == sells*FEE
            and fee == paid - buys + sells - received, "MARK commission")
    require(after == Q(mark["full_nav_usd"]) > 0 and total == Q(mark["full_equity_usd"])
            and after == total + settled - paid + unsettled + received + rights, "MARK NAV")
    weights = {}
    for row in entries:
        weight = row["final_usd"]/after
        row.update(weight=weight, weight_exact=str(weight))
        if weight:
            weights[row["security_id"]] = weight
    rest = 1 - sum(weights.values())
    require(rest >= 0 and rest*after == after-total, "residual")
    summary = dict(portfolio=model, nav_before_usd=nav, buys_usd=buys, sells_usd=sells,
                   commission_usd=fee, nav_after_usd=after, equity_usd=total,
                   residual_usd=after-total, residual_weight=rest, nav_ratio=after/nav,
                   mark_nav_before_usd=mark_before, mark_fee_usd=paid-buys+sells-received,
                   mark_nav_after_usd=Q(mark["full_nav_usd"]), reconciliation="PASS")
    return Book(nav, after, weights), summary, entries


def load_books(source):
    base = R38/"results/sol_1/output"
    def select(path, field, value, *extra):
        data = [r for r in source.csv(path) if r[field] == value]
        require(all((r["scope"], r["authorization"], r["submission"]) ==
                    ("CONDITIONAL", "NOT_GRANTED", "STOP") for r in data), "boundary")
        return unique(data, "model", "signal", *extra)

    states = select(base/"scenarios.csv", "case", "BEFORE")
    issues = select(base/"issues.csv", "case", "BEFORE", "security_id")
    marks = select(R40/"inputs/limits.csv", "price", "MARK")
    decisions = unique(source.csv(R39/"inputs/decision.csv"), "model", "signal", "security_id")
    require(states.keys() == marks.keys() == {(m, SIGNAL) for m in COVERAGE}
            and decisions.keys() == issues.keys() and len(decisions) == 59, "decision keys")
    books, summaries, weights = {}, [], []
    for m, counts in COVERAGE.items():
        positions = {k[2]: row for k, row in issues.items() if k[:2] == (m, SIGNAL)}
        changes = {sid: int(decisions[m, SIGNAL, sid]["cash_limited_signed"]) for sid in positions}
        require((len(changes), sum(d != 0 for d in changes.values())) == counts, f"coverage {m}")
        books[m], summary, entries = portfolio(m, states[m, SIGNAL], marks[m, SIGNAL], positions, changes)
        summaries.append(summary)
        weights.extend(entries)
    return books, summaries, weights
