"""Учебная сверка по двум выпускам и трем вариантам выплаты."""

from dataclasses import asdict

from claims import Ledger, apply_event, cash_snapshot


PLAN = '2021-01-04'
OPEN = {'TEST_A': 60, 'TEST_B': 80}


def event(event_id, kind, on, **terms):
    return {'id': event_id, 'kind': kind, 'on': on, **terms}


def example_events(case):
    return [
        event('div-a', 'DIVIDEND', '2020-12-29', issue='TEST_A', rate_micro=250_000, planned_on=PLAN),
        event('div-b', 'DIVIDEND', '2020-12-29', issue='TEST_B', rate_micro=100_000,
              planned_on=None if case == 'NO_PLAN' else PLAN),
        event('sale-a', 'SALE', '2020-12-30', issue='TEST_A', shares=20, price_micro=10_000_000,
              fee_bp=3, planned_on=PLAN),
        event('sale-b', 'SALE', '2020-12-30', issue='TEST_B', shares=10, price_micro=20_000_000,
              fee_bp=3, planned_on=PLAN),
        event('index-exit-a', 'INDEX_EXIT', '2020-12-31', issue='TEST_A'),
        event('split-a', 'SPLIT', '2020-12-31', issue='TEST_A', numerator=3, denominator=2),
        event('rename-a', 'RENAME', '2020-12-31', issue='TEST_A', old_alias='TEST_A', new_alias='TEST_A_NEW'),
        event('reuse-a', 'REUSE_ALIAS', '2020-12-31', issue='TEST_OTHER', alias='TEST_A'),
    ]


def teaching_examples():
    panel, details = [], {}
    checkpoints = ('2020-12-31', '2021-01-04', '2021-01-05', '2021-01-08', '2021-01-11')
    for case in ('FULL', 'DELAY_B', 'NO_PLAN'):
        actions = example_events(case)
        regular = ('div-a', 'sale-a', 'sale-b') + (('div-b',) if case == 'FULL' else ())
        actions.extend(event(f'credit-{key}', 'CREDIT', PLAN, claim_id=key) for key in regular)
        actions.append(event('delist-b', 'DELIST_UNKNOWN', PLAN, issue='TEST_B'))
        actions.extend(event(f'release-{key}', 'RELEASE', '2021-01-05', claim_id=key) for key in regular)
        if case == 'DELAY_B':
            actions.extend([
                event('delay-div-b', 'RESCHEDULE', '2021-01-08', claim_id='div-b', planned_on='2021-01-08'),
                event('credit-div-b', 'CREDIT', '2021-01-08', claim_id='div-b'),
                event('release-div-b', 'RELEASE', '2021-01-11', claim_id='div-b'),
            ])
        state = Ledger.opening(OPEN)
        statuses, snapshots = [], []
        index = 0
        for checkpoint in checkpoints:
            while index < len(actions) and actions[index]['on'] <= checkpoint:
                action = actions[index]
                transition = apply_event(state, action)
                if transition.status == 'STOP':
                    raise ValueError(f'TEACHING_EXAMPLE {action["id"]} {transition.reason}')
                state = transition.state
                statuses.append({'id': action['id'], 'status': transition.status, 'reason': transition.reason})
                index += 1
            row = {'scenario': case, 'as_of': checkpoint, **cash_snapshot(state, checkpoint)}
            panel.append(row)
            snapshots.append({**row, 'claims': {key: asdict(value) for key, value in state.claims.items()}})
        details[case] = {'actions': actions, 'statuses': statuses, 'snapshots': snapshots,
                         'positions': state.positions, 'aliases': state.aliases}
    return panel, {'status': 'SYNTHETIC_ONLY', 'opening_positions': OPEN, 'scenarios': details}
