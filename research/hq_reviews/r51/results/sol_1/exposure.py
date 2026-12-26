"""Стоимости вариантов и вклад отдельных исполнений"""

from dataclasses import dataclass
from fractions import Fraction

from .inputs import CENT, DATES, FIRST, LAST, MODELS, SCOPE, check


VARIANTS = ("OLD", "EXIT", "FULL")
ACTIONS = ("REQUIRED_EXIT", "ACTIVE_SELL", "BUY", "KEPT", "ZERO")


@dataclass(frozen=True)
class State:
    nav: int
    equity: int
    values: dict[str, int]
    fee: int


def action(position):
    if position.change < 0:
        return "ACTIVE_SELL" if position.active else "REQUIRED_EXIT"
    if position.change > 0:
        return "BUY"
    return "KEPT" if position.before else "ZERO"


def mark_move(position, rights):
    return CENT * (position.last_cents - position.first_cents) + rights[position.sid]


def mark_state(positions, rights, base_nav, day, variant):
    nav, fee = base_nav, 0
    values = {}
    for sid, position in positions.items():
        included = variant == "FULL" or variant == "EXIT" and not position.active
        quantity = position.after if included else position.before
        if included:
            fee += position.fee
        if day == FIRST:
            cents = position.first_cents
        else:
            cents = position.last_cents
            nav += quantity * mark_move(position, rights)
        values[sid] = CENT * quantity * cents
    check(nav > fee, "неположительный NAV варианта", (day, variant))
    return State(nav - fee, sum(values.values()), values, fee)


def exposure_rows(positions, levels, rights):
    rows = []
    states = {}
    for model in MODELS:
        book = positions[model]
        base_nav = levels[model, FIRST].nav + sum(position.fee for position in book.values())
        for day in DATES:
            accepted = levels[model, day]
            for variant in VARIANTS:
                state = mark_state(book, rights, base_nav, day, variant)
                states[model, day, variant] = state
                if variant == "FULL":
                    check((state.equity, state.nav) == (accepted.equity, accepted.nav),
                          "FULL расходится с опубликованным уровнем R50", (model, day))
                largest = max(state.values.values())
                top = [sid for sid, value in state.values.items() if value == largest]
                excessive = [sid for sid, value in state.values.items() if 10 * value > state.nav]
                slack80 = Fraction(4 * state.nav - 5 * state.equity, 5)
                slack10 = Fraction(state.nav - 10 * largest, 10)
                rows.append(dict(
                    scope=SCOPE, model=model, date=day, variant=variant, fee_micro=state.fee,
                    equity_micro=state.equity, nav_micro=state.nav, equity_share=Fraction(state.equity, state.nav),
                    largest_share=Fraction(largest, state.nav), largest_issues=" ".join(top),
                    largest_symbols=" ".join(book[sid].symbol for sid in top),
                    above_10_issues=" ".join(excessive), above_10_symbols=" ".join(book[sid].symbol for sid in excessive),
                    slack80_micro=slack80, slack10_micro=slack10,
                    meets_both="YES" if slack80 >= 0 and slack10 >= 0 else "NO",
                ))
    return rows, states


def action_rows(positions, rights, states):
    details, totals = [], []
    for model in MODELS:
        model_rows = []
        for position in positions[model].values():
            rate = rights[position.sid]
            price_effect = CENT * position.change * (position.last_cents - position.first_cents)
            rights_effect = position.change * rate
            model_rows.append(dict(
                scope=SCOPE, model=model, security_id=position.sid, symbol=position.symbol, action=action(position),
                active=int(position.active), before=position.before, change=position.change, after=position.after,
                close_0203_cents=position.first_cents, close_0228_cents=position.last_cents,
                new_right_per_share_micro=rate, fee_micro=position.fee,
                delta_equity_0203_micro=CENT * position.change * position.first_cents,
                delta_equity_0228_micro=CENT * position.change * position.last_cents,
                price_effect_micro=price_effect, rights_effect_micro=rights_effect,
                terminal_gain_micro=price_effect + rights_effect - position.fee,
            ))
        details.extend(model_rows)
        group_gains = {}
        for name in ACTIONS:
            group = [row for row in model_rows if row["action"] == name]
            fields = (
                "fee_micro", "delta_equity_0203_micro", "delta_equity_0228_micro",
                "price_effect_micro", "rights_effect_micro", "terminal_gain_micro",
            )
            metrics = {field: sum(row[field] for row in group) for field in fields}
            totals.append(dict(scope=SCOPE, model=model, action=name, positions=len(group), **metrics))
            group_gains[name] = metrics["terminal_gain_micro"]
        end_old, end_exit, end_full = (states[model, LAST, variant].nav for variant in VARIANTS)
        check(group_gains["REQUIRED_EXIT"] == end_exit - end_old
              and group_gains["ACTIVE_SELL"] + group_gains["BUY"] == end_full - end_exit,
              "не сходятся вклады действий и конечные уровни", (model,))
    return details, totals
