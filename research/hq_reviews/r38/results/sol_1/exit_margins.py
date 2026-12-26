"""Условная оценка неизменных активных остатков при полном выходе"""
from fractions import Fraction
from math import ceil

from research.hq_reviews.r20.results.sol_1.run import FEE_FACTOR
from research.hq_reviews.r26.results.sol_1 import decision
from research.hq_reviews.r29.results.sol_1.sources import require, rows


EQUITY_CAP = Fraction(4, 5)
ISSUE_CAP = Fraction(1, 10)
SELL_FEE = FEE_FACTOR - 1


def _book(packet, active_ids):
    key = packet.model, packet.signal
    states = rows(packet.files["state.csv"], decision.STATE)
    require(len(states) == 1, key, "нужна одна строка счета")
    state, = states
    require((state["model"], state["signal"]) == key, key, "состояние другой книги или даты")
    nav, cash, pending, rights = (decision.exact(state[name], key, name) for name in decision.STATE[2:])
    require(nav > 0 and min(cash, pending, rights) >= 0, key, "некорректные суммы счета")
    holdings = decision.issue_index(rows(packet.files["holdings.csv"], decision.HOLDINGS), *key, "остатки")
    marks = decision.issue_index(rows(packet.files["marks.csv"], decision.MARKS), *key, "отметки")
    require(holdings.keys() == marks.keys(), key, "неполные остатки или отметки", "UNKNOWN")
    require(set(active_ids) <= marks.keys(), key, "пропущен активный выпуск", "UNKNOWN")
    require(
        all(mark["active"] in ("0", "1") for mark in marks.values())
        and [sid for sid, mark in marks.items() if mark["active"] == "1"] == active_ids,
        key, "состав или порядок активных выпусков отличается от описи",
    )
    positions = {}
    for sid, holding in holdings.items():
        issue = *key, sid
        quote = marks[sid]
        qty = decision.exact(holding["held_shares"], issue, "held_shares")
        mark = decision.exact(quote["mark_usd"], issue, "mark_usd")
        require(qty >= 0 and qty.denominator == 1, issue, "остаток должен быть целым неотрицательным")
        require(mark == decision.exact(holding["mark_usd"], issue, "mark_usd в остатках") and mark > 0,
                issue, "отметки расходятся или неположительны")
        positions[sid] = int(qty), mark, quote["active"] == "1"
    equity = sum(qty * mark for qty, mark, _ in positions.values())
    require(nav == cash + pending + rights + equity, key, "NAV не сходится с компонентами счета")
    return nav, cash, pending, rights, positions


def _sale_values(key, positions, limit_rows):
    exiting = {sid for sid, (qty, _, active) in positions.items() if qty and not active}
    limits = {}
    for row in limit_rows:
        sid = row["security_id"]
        issue = *key, sid
        require((row["model"], row["signal"], row["authorization"]) == (*key, "NOT_GRANTED")
                and sid in exiting and sid not in limits, issue, "лишний, повторный или чужой лимит выхода")
        qty, mark, _ = positions[sid]
        declared_qty = decision.exact(row["shares"], issue, "shares")
        declared_mark = decision.exact(row["mark_usd"], issue, "mark_usd")
        limit = decision.exact(row["sell_limit_cents"], issue, "sell_limit_cents")
        require((declared_qty, declared_mark, limit) == (qty, mark, ceil(95 * mark)) and 0 < limit / 100 <= mark,
                issue, "остаток, отметка или лимит выхода расходятся с R25")
        limits[sid] = qty * limit / 100
    require(limits.keys() == exiting, key, "пропущен лимит положительного остатка на выход", "UNKNOWN")
    at_marks = sum((qty * mark for qty, mark, active in positions.values() if not active), Fraction())
    return at_marks, sum(limits.values(), Fraction())


def _threshold(context, constraint, sid, cap, exposure, nav, exiting, low, high, first):
    threshold_nav = exposure / cap if exposure else None
    loss = nav - threshold_nav if threshold_nav is not None else None
    if loss is None:
        status = "ZERO_EXPOSURE"
    elif loss < low:
        status = "BELOW_INTERVAL"
    elif loss > high:
        status = "ABOVE_INTERVAL"
    else:
        status = "IN_INTERVAL"
    return dict(
        **context, constraint=constraint, security_id=sid, exposure_usd=exposure, cap=cap,
        first_for_cap=first, nav_at_equality_usd=threshold_nav, loss_at_equality_usd=loss,
        additional_loss_vs_mark_sale_usd=loss - low if loss is not None else None,
        proceeds_at_equality_usd=exiting - loss if loss is not None else None,
        interval_low_loss_usd=low, interval_high_loss_usd=high, reachable=status == "IN_INTERVAL", status=status,
    )


def assess(packet, active_ids, limits):
    """Вернуть три среза счета, запасы каждого выпуска и точные пороги равенства"""
    model, signal = key = packet.model, packet.signal
    nav, cash, pending, rights, positions = _book(packet, active_ids)
    exit_marks, exit_limits = _sale_values(key, positions, limits)
    context = dict(model=model, signal=signal, scope="CONDITIONAL", authorization="NOT_GRANTED", submission="STOP")
    low = exit_marks * SELL_FEE
    high = exit_marks - exit_limits * (1 - SELL_FEE)
    totals, issues = [], []
    for case, gross in (("BEFORE", None), ("AT_MARK", exit_marks), ("AT_LIMIT", exit_limits)):
        sold = gross is not None
        commission = gross * SELL_FEE if sold else Fraction()
        receivable = gross - commission if sold else Fraction()
        loss = exit_marks - receivable if sold else Fraction()
        new_nav = nav - loss
        require(new_nav > 0, key, "NAV неположителен")
        equity = Fraction()
        slacks = {}
        for sid, (qty, mark, active) in positions.items():
            kept = qty if active or not sold else 0
            value = kept * mark
            equity += value
            slack = ISSUE_CAP * new_nav - value
            slacks[sid] = slack
            issues.append(dict(
                **context, case=case, security_id=sid, active=active, shares=kept, mark_usd=mark,
                value_usd=value, weight=value / new_nav, slack_10_usd=slack,
            ))
        require(new_nav == equity + cash + pending + receivable + rights, key, "не сходится условный NAV")
        tightest = min(slacks.values(), default=None)
        totals.append(dict(
            **context, case=case, nav_usd=new_nav, settled_usd=cash, prior_unsettled_usd=pending,
            exit_receivable_usd=receivable, unsettled_usd=pending + receivable, rights_usd=rights,
            gross_exit_usd=gross if sold else Fraction(), commission_usd=commission, loss_usd=loss,
            equity_usd=equity, equity_weight=equity / new_nav, slack_80_usd=EQUITY_CAP * new_nav - equity,
            min_slack_10_usd=tightest, tightest_issues=tuple(sid for sid, slack in slacks.items() if slack == tightest),
        ))

    remaining = {sid: qty * mark if active else Fraction() for sid, (qty, mark, active) in positions.items()}
    active_value = sum(remaining.values(), Fraction())
    largest = max(remaining.values(), default=Fraction())
    thresholds = [_threshold(context, "EQUITY_80", "", EQUITY_CAP, active_value, nav, exit_marks, low, high,
                             active_value > 0)]
    thresholds.extend(
        _threshold(context, "ISSUE_10", sid, ISSUE_CAP, value, nav, exit_marks, low, high, value > 0 and value == largest)
        for sid, value in remaining.items()
    )
    return totals, issues, thresholds
