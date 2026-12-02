"""Independent exact checks of the HP sensitivity checkpoints and cash journals."""

from argparse import ArgumentParser
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
PARENT = HERE.parent / 'annual_forecast_pair'
BALANCES = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')


def digest(data):
    return sha256(data).hexdigest()


def verified_bytes(path, expected):
    raw = path.read_bytes()
    assert digest(raw) == expected, path
    return raw


def verify(output, parent=PARENT):
    raw = (output / 'summary.json').read_bytes()
    summary = json.loads(raw)
    plan_data = verified_bytes(HERE / 'protocol.json', summary['receipt']['protocol_sha256'])
    hp = json.loads(plan_data)
    verified_bytes(HERE / 'market_input.json', summary['receipt']['market_input_sha256'])
    for name, expected in hp['parent_hashes'].items():
        verified_bytes(parent / name, expected)
    tail_levels = set(json.loads((parent / 'protocol.json').read_bytes())['tail_levels'])
    old = json.loads((parent / 'sensitivity_summary.json').read_bytes())['sensitivity']
    baseline = json.loads((parent / 'primary_summary.json').read_bytes())['primary']
    assert old['separated'] == summary['R26_separated']
    verified_bytes(HERE.parents[2] / 'tools/s09/m04_annual_pair_hp_carry.py', summary['receipt']['runner_sha256'])
    frozen_paths = set()
    for law in (baseline, *old.values()):
        for role, arm in law['arms'].items():
            for row in arm['cases']:
                stem = f'regime_{row["regime"]}-{row["access"]}-{role}.json.gz'
                path = parent / 'checkpoints_certified' / stem
                verified_bytes(path, row['checkpoint_sha256'])
                if row['loss_usd'] is not None:
                    frozen_paths.add(path)
    assert len(frozen_paths) == 24
    variants = summary['post_hoc']
    assert set(variants) == set(hp['variants'])
    books, marks_count, warm_prefix_marks = {}, 0, 0
    for variant, law in variants.items():
        assert set(law['arms']) == set(old['separated']['arms'])
        for role, arm in law['arms'].items():
            prior = old['separated']['arms'][role]
            assert prior['complete_mass'] == '3/4' and prior['unresolved_mass'] == '1/4' and prior['tail'] == {}
            assert arm['complete_mass'] == '1' and arm['unresolved_mass'] == '0'
            dist = []
            for base, new in zip(prior['cases'], arm['cases'], strict=True):
                assert all(base[k] == new[k] for k in ('regime', 'access', 'weight'))
                dist.append((Fraction(new['loss_usd']), Fraction(new['weight'])))
                if new['source'] == 'R26':
                    assert base == {k: v for k, v in new.items() if k != 'source'}
                    continue
                regime = base['regime']
                assert base['loss_usd'] is None and base['access'] == 'separated_1'
                old_path = parent / 'checkpoints_certified' / f'regime_{regime}-separated_1-{role}.json.gz'
                old_ledger = json.loads(gzip.decompress(verified_bytes(old_path, base['checkpoint_sha256'])))['ledger']
                path = output / f'regime_{regime}-{role}-{variant}.json.gz'
                book = json.loads(gzip.decompress(verified_bytes(path, new['checkpoint_sha256'])))
                ledger = book['ledger']
                rows = ledger['daily_common']
                assert book['status'] == 'complete' and book['receipt'] == summary['receipt']
                assert len(rows) == 253 and rows[0]['date'] == '2019-12-31' and rows[-1]['date'] == '2020-12-30'
                assert len(ledger['decisions']) == 12 and Fraction(ledger['accounting_full_own_trace']['maximum_nav_error_usd']) == 0
                assert all(sum(Fraction(row[key]) for key in BALANCES) == Fraction(row['nav_usd']) for row in rows)
                assert Fraction(rows[0]['nav_usd']) - Fraction(rows[-1]['nav_usd']) == Fraction(new['loss_usd'])
                for name in ('orders_common', 'fills_common', 'daily_common'):
                    when = (lambda r: r['date']) if name == 'daily_common' else (lambda r: r[0])
                    assert old_ledger[name] == [r for r in ledger[name] if when(r) <= old_ledger['last_mark']]
                assert all(r[1] != hp['security_id'] or r[0] <= old_ledger['last_mark'] for r in ledger['fills_common'])
                assert all(value['selection_draws_sha256'] == ledger['decisions'][day]['selection_draws_sha256']
                           for day, value in old_ledger['decisions'].items())
                marks_count += len(rows)
                warm_prefix_marks += len(old_ledger['daily_common'])
                books[(regime, role, variant)] = book
            assert sum(weight for _, weight in dist) == 1
            assert set(arm['tail']) == tail_levels
            for level, actual in arm['tail'].items():
                alpha = Fraction(level)
                var = min(x for x, _ in dist if sum(w for y, w in dist if y <= x) >= alpha)
                es = var + sum(w * max(x - var, 0) for x, w in dist) / (1 - alpha)
                assert (Fraction(actual['VaR_usd']), Fraction(actual['ES_usd'])) == (var, es)
        fixed, ml = [law['arms'][role]['tail'] for role in ('relative_fixed_blend', 'relative_ml_joint')]
        assert {level: {key: str(Fraction(value) - Fraction(fixed[level][key])) for key, value in risk.items()}
                for level, risk in ml.items()} == law['candidate_minus_control']
    checks = {}
    for name, observed in summary['cash_comparisons'].items():
        regime, role = name.split('/')
        price, dividend = [books[(regime, role, variant)] for variant in ('price_only', 'price_and_dividend')]
        assert not price['cash_journal']
        accrued, released = dividend['cash_journal']
        amount = Fraction(accrued['held_units']) * Fraction(hp['dividend']['usd_per_share'])
        assert accrued['phase'] == 'BEFORE_OPEN' and accrued['date'] == hp['dividend']['ex_date']
        assert released['phase'] == 'PAYMENT' and released['date'] == hp['dividend']['payable_date']
        assert Fraction(accrued['cash_change_usd']) == 0
        assert Fraction(accrued['amount_usd']) == Fraction(released['amount_usd']) == Fraction(released['cash_change_usd']) == amount
        terminal = Fraction(price['terminal_loss_usd']) - Fraction(dividend['terminal_loss_usd'])
        assert Fraction(observed['conditional_cash_entitlement_usd']) == amount
        assert Fraction(observed['terminal_nav_change_usd']) == terminal
        checks[name] = {'scenario_entitlement_usd': str(amount), 'terminal_nav_change_usd': str(terminal)}
    assert len(books) == 12 and len(checks) == 6 and marks_count == 3036
    return {'summary_sha256': digest(raw), 'books': len(books), 'original_complete_books_preserved': len(frozen_paths),
            'independent_daily_marks': marks_count, 'original_prefix_marks_matched': warm_prefix_marks,
            'exact_tail_and_cash_journals_verified': True, 'cash_checks': checks}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('checkpoints', nargs='?', default=HERE / 'checkpoints', type=Path)
    parser.add_argument('--parent', default=PARENT, type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.checkpoints, args.parent), indent=2))
