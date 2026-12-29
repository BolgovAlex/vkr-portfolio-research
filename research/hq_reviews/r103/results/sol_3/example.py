"""Фиксированные учебные суммы и аналитические границы резерва."""

from rights import accrue, available, register


OLD = (60, 80)
POST_SALE = (40, 70)
UNITS = (250_000, 100_000)
SALE_MICRO = 399_880_000
PLAN = '2021-01-04'
OPENING = '2021-01-05'
LATE_CREDIT = '2021-01-08'
LATE_RELEASE = '2021-01-11'
LIMITS_CENTS = (1001, 2002)
RESERVE_MICRO = tuple(cents * (10_000 + 3) for cents in LIMITS_CENTS)
SCENARIOS = {
    'FULL': (), 'DELAY_RIGHT_B': ('right-b',), 'DELAY_SALE': ('sale',),
    'DELAY_BOTH': ('right-b', 'sale'), 'RIGHT_B_NO_PLAN': ('right-b',),
}


def evidence(claim, phase, on, **fields):
    return {'id': f'{claim}-{phase}', 'claim': claim, 'phase': phase, 'on': on, **fields}


def teaching_examples():
    timeline, thresholds, details = [], [], {}
    totals = {}
    for name, delayed in SCENARIOS.items():
        amounts = {'right-a': accrue(OLD, (UNITS[0], 0)), 'right-b': accrue(OLD, (0, UNITS[1])), 'sale': SALE_MICRO}
        records = []
        for claim, amount in amounts.items():
            unknown = name == 'RIGHT_B_NO_PLAN' and claim == 'right-b'
            kind = 'SALE' if claim == 'sale' else 'RIGHT'
            accrued_on = '2020-12-30' if kind == 'SALE' else '2020-12-29'
            records.append(evidence(claim, 'ACCRUE', accrued_on, kind=kind, amount=amount,
                                    planned_on=None if unknown else PLAN))
            if not unknown:
                records.extend([
                    evidence(claim, 'CREDIT', LATE_CREDIT if claim in delayed else PLAN),
                    evidence(claim, 'RELEASE', LATE_RELEASE if claim in delayed else OPENING),
                ])
        records.append(dict(records[0]))
        details[name] = {'events': records, 'snapshots': []}
        for on in ('2020-12-31', PLAN, OPENING, LATE_CREDIT, LATE_RELEASE):
            state = register(0, on, records)
            details[name]['snapshots'].append(state)
            row = {key: value for key, value in state.items() if key != 'receipts'}
            timeline.append({'scenario': name, **row})
            if on == OPENING:
                totals[name] = state['available']
    full = available(0, SALE_MICRO, accrue(OLD, UNITS))
    for name, total in totals.items():
        a, b = RESERVE_MICRO
        thresholds.append({'scenario': name, 'opening': OPENING, 'available_if_zero_base_cash_micro': total,
                           'max_a_only': total // a, 'max_b_only': total // b,
                           'max_a_plus_twice_b': total // a,
                           'reserve_changes_lower_exclusive_micro': total if name != 'FULL' else None,
                           'reserve_changes_upper_inclusive_micro': full if name != 'FULL' else None})
    summary = {'status': 'SYNTHETIC_ONLY', 'prior_quantities': OLD, 'post_sale_quantities': POST_SALE,
               'rights_earned_micro': accrue(OLD, UNITS), 'wrong_post_trade_rights_micro': accrue(POST_SALE, UNITS),
               'prior_sale_micro': SALE_MICRO, 'limit_cents': LIMITS_CENTS, 'reserve_per_share_micro': RESERVE_MICRO,
               'availability_at_open_micro': totals}
    return summary, timeline, thresholds, details
