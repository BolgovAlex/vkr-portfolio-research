"""Зафиксировать веса и терминальные потери из локальных книг М05."""

from argparse import ArgumentParser
from collections import Counter
from decimal import Decimal
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
JOINT = Path('m05_joint_2026-11-25')
STRESS = Path('m05_2026-11-25_stress')
JOINT_ARMS = ('published', 'market_sensitive')
STRESS_ARMS = ('archive', 'gap', 'gap_and_interruption')


def terminal(book, final, initial):
    assert book['complete'] and book['last_mark'] == final and book['trace']['stop'] is None
    assert len(book['trace']['daily_common']) == 253
    loss = book['terminal_loss_usd']
    assert Decimal(loss) == initial - Decimal(book['trace']['daily_common'][-1]['nav_usd'])
    return loss


def prefix(trace, cut):
    return (
        {day: {key: value for key, value in decision.items() if key != 'after_trade'}
         for day, decision in trace['decisions'].items() if day < cut},
        [row for row in trace['daily_common'] if row['date'] < cut],
        [row for row in trace['orders_common'] if row[0] < cut],
        [row for row in trace['fills_common'] if row[0] < cut],
    )


def freeze(workspace):
    receipts = {}

    def read(path, expected=None):
        payload = (workspace / path).read_bytes()
        digest = sha256(payload).hexdigest()
        assert expected is None or digest == expected, path
        receipts[path.as_posix()] = digest
        return json.loads(gzip.decompress(payload) if path.suffix == '.gz' else payload)

    plan = read(JOINT / 'protocol.json')
    assessment = read(JOINT / 'assessment.json')
    frozen = read(JOINT / 'frozen_caps.json', assessment['frozen_caps_sha256'])
    assert frozen['protocol_sha256'] == receipts[(JOINT / 'protocol.json').as_posix()]
    calibration = read(JOINT / 'calibration.json')
    initial = Decimal(plan['initial_capital_usd'])
    profiles = {
        key: {**{name: plan['profiles'][key.split('/')[0]][name] for name in ('alpha', 'limit_usd')},
              'cap': str(cap)}
        for key, cap in frozen['selected'].items()
    }
    joint_periods = {}
    for period, calendars, checks, audit in (
        ('fit', plan['fit_calendars'], frozen['fit_receipts'], assessment['validation_sample']['atom_weights']),
        ('calendar_2021', plan['calendar_check'], assessment['calendar_receipts'],
         assessment['calendar_result']['atom_weights']),
    ):
        records = []
        for origin, final in calendars.items():
            for regime in calibration['regimes']:
                path = JOINT / 'accounts' / f"{origin}-{regime['id']}.json.gz"
                bundle = read(path, checks[path.name])
                assert (
                    bundle['origin'] == origin and bundle['terminal'] == final and bundle['regime'] == regime['id']
                    and bundle['protocol_sha256'] == frozen['protocol_sha256']
                    and bundle['benchmark_sha256'] == calibration['benchmark_sha256']
                )
                if period == 'calendar_2021':
                    assert bundle['frozen_caps_sha256'] == assessment['frozen_caps_sha256']
                dates = bundle['market']['blocked_execution_dates']
                first_block = min(dates) if dates else None
                assert bool(first_block) == bool(bundle['market']['removed_native_trade_keys'])
                key = next(iter(bundle['outcomes']))
                first_close = bundle['outcomes'][key]['trace']['daily_common'][1]['date']
                assert origin < first_close < (first_block or final)
                first_return = Decimal(str(regime['levels'][1])) - 1
                mass = Fraction(regime['weight']) / len(calendars)
                assert [item for item in audit if item[:2] == [origin, regime['id']]] == [
                    [origin, regime['id'], arm, str(mass / 2)] for arm in JOINT_ARMS
                ]
                losses = {}
                for name, profile in profiles.items():
                    standard, limited = (bundle['outcomes'][f"{arm}/{name}/{profile['cap']}"] for arm in JOINT_ARMS)
                    if first_block:
                        assert prefix(standard['trace'], first_block) == prefix(limited['trace'], first_block)
                    else:
                        assert standard == limited
                    losses[name] = [terminal(standard, final, initial), terminal(limited, final, initial)]
                records.append({
                    'origin': origin, 'regime': regime['id'], 'mass': str(mass),
                    'first_session': first_close, 'modeled_first_session_spy_return': str(first_return),
                    'first_blocked_execution': first_block, 'terminal_losses_usd': losses,
                })
        joint_periods[period] = records

    stress = read(STRESS / 'verification.json')
    cap = '0.5'
    selected = {key: row for key, row in profiles.items() if key.startswith('conservative/')}
    assert all(row['cap'] == cap for row in selected.values())
    counts = Counter(origin for origin, _ in stress['atoms'])
    assert sorted(counts.values()) == [3, 3, 3, 3]
    records = []
    for origin in counts:
        bundle = read(STRESS / f'{origin}.json.gz', stress['archives_sha256'][origin]['persistent'])
        final = stress['start_and_end'][origin]['end_close']
        assert bundle['base_close'] == origin and bundle['end_close'] == final
        assert [arm for day, arm in stress['atoms'] if day == origin] == list(STRESS_ARMS)
        losses = {}
        for name in selected:
            losses[name] = [terminal(bundle['outcomes'][f'{arm}/{cap}/{name}'], final, initial) for arm in STRESS_ARMS]
        records.append({'origin': origin, 'mass': str(Fraction(1, len(counts))), 'terminal_losses_usd': losses})
    return {
        'source_sha256': receipts, 'joint_profiles': profiles,
        'joint_reference_access_mass': plan['access_scenario_probability'], 'joint': joint_periods,
        'persistent_stress': {'profiles': selected, 'reference_mass': '2/3', 'interruption_within_stress': '1/2',
                              'atoms': records},
    }


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, default=HERE.parents[1])
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(freeze(args.workspace), indent=2, ensure_ascii=False) + '\n'
    target = HERE / 'inputs.json'
    if args.check:
        assert target.read_text() == payload
    else:
        target.write_text(payload)
