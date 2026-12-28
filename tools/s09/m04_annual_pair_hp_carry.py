"""Post hoc HP holding-value and conditional dividend replay of six R26 stops."""

from argparse import ArgumentParser
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import platform
import re
import runpy
import tempfile
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
import scipy
from threadpoolctl import threadpool_limits

from tools.s09 import m04_kelly_pair as pair
from tools.stage_close.s03 import load_json


REPO = Path(__file__).resolve().parents[2]
S09 = REPO / 'research/stages/s09/conditional_path_2020'
STUDY = S09 / 'hp_carry_sensitivity'
PARENT = S09 / 'annual_forecast_pair'
MARKET = REPO / 'research/algorithm_growth/annual_joint_caps'


def unpack(path):
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        return json.load(stream)


def validate_parent(annual, plan):
    for name, expected in plan['parent_hashes'].items():
        annual['locked'](PARENT / name, expected)
    summary = load_json(PARENT / 'sensitivity_summary.json')
    source = PARENT / 'checkpoints_certified'
    finished = set()
    missing = {}
    primary = load_json(PARENT / 'primary_summary.json')['primary']
    for law in (primary, *summary['sensitivity'].values()):
        for role, arm in law['arms'].items():
            for row in arm['cases']:
                case = (row['regime'], row['access'], role)
                path = annual['case_path'](source, *case)
                annual['locked'](path, row['checkpoint_sha256'])
                if row['loss_usd'] is None:
                    assert row['access'] == 'separated_1'
                    record = unpack(path)
                    stop = record['ledger']['stop']
                    assert record['status'] == 'incomplete' and stop['reason'] == 'missing_fresh_close'
                    assert stop['key'] == plan['security_id'] and stop['day'] == plan['first_added_date']
                    missing[case] = record
                else:
                    finished.add(case)
    assert len(finished) == 24 and len(missing) == 6
    return summary, source, missing


def add_inputs(plan, tape, data, days):
    key = plan['security_id']
    assert all(data[name] == plan[name] for name in ('security_id', 'symbol', 'currency', 'primary_mic'))
    dates = [d for d in days if str(d) >= plan['first_added_date']]
    closes = data['nominal_closes_usd']
    assert set(closes) == set(map(str, dates)) and len(closes) == plan['added_market_sessions']
    assert str(dates[-1]) == plan['last_added_date']
    assert all(re.fullmatch(r'\d+\.\d{2}', value) and Decimal(value) > 0 for value in closes.values())
    expected = frozenset((d, key) for d in dates)
    assert not expected & tape[7]
    marks, inserted = pair.year_end.insert_holding_marks(
        tape[0], {key: {d: float(closes[str(d)]) for d in dates}}, tape[7],
    )
    assert inserted == expected
    pd.testing.assert_frame_equal(marks.loc[tape[0].index], tape[0], check_dtype=False)
    assert (marks.loc[[(pd.Timestamp(d), key) for d in dates], 'quote_status'] == 'supplemental_nominal_valuation_only').all()
    price_only = (marks, *tape[1:])
    term = plan['dividend']
    supplied = data['dividend']
    assert all(supplied[field] == term[field] for field in ('ex_date', 'record_date', 'payable_date', 'usd_per_share'))
    ex, record, pay = [date.fromisoformat(term[field]) for field in ('ex_date', 'record_date', 'payable_date')]
    assert date.fromisoformat(supplied['declared_date']) <= ex < record < pay
    assert {ex, record, pay} <= set(dates)
    assert not any(key in events for d, events in tape[1].items() if d >= dates[0])
    event = SimpleNamespace(security_id=key, basis_failure=False, cash_failure=False, split_ratio=1,
                            cash_usd=Decimal(term['usd_per_share']), payable_on=pd.Timestamp(pay),
                            event_status='hp_post_hoc_conditional_dividend', event_evidence=term['issuer'])
    actions = {**tape[1], ex: {**tape[1].get(ex, {}), key: event}}
    return {'price_only': price_only, 'price_and_dividend': (marks, actions, *tape[2:])}


@contextmanager
def cash_journal(plan):
    ledger = pair.gate.replay.ENGINE.ledger
    identity = f'{plan["security_id"]}:{plan["dividend"]["ex_date"]}'
    audit = []
    original = ledger.Ledger.apply

    def monitored(book, action):
        if getattr(action, 'claim_id', None) != identity:
            return original(book, action)
        before = book.state
        outcome = original(book, action)
        after = book.state
        action_type = type(action).__name__
        if isinstance(action, ledger.DividendEntitlement):
            assert identity not in before.receivables and identity in after.receivables
            amount = after.receivables[identity].amount
            shares = before.positions[plan['security_id']]
            assert amount == shares * Decimal(plan['dividend']['usd_per_share'])
            assert after.cash == before.cash and action.when.phase == ledger.Phase.BEFORE_OPEN
            assert action.when.day.isoformat() == plan['dividend']['ex_date']
            assert action.pay_date.isoformat() == plan['dividend']['payable_date']
        else:
            assert isinstance(action, ledger.PayClaim)
            amount = before.receivables[identity].amount
            shares = before.positions[plan['security_id']]
            assert identity not in after.receivables and after.cash - before.cash == amount
            assert action.when.phase == ledger.Phase.PAYMENT and action.when.day.isoformat() == plan['dividend']['payable_date']
        audit.append({'action': action_type, 'date': str(action.when.day), 'phase': action.when.phase.name,
                      'claim_id': identity, 'held_units': str(shares), 'amount_usd': str(amount),
                      'cash_change_usd': str(after.cash - before.cash)})
        return outcome

    with patch.object(ledger.Ledger, 'apply', monitored):
        yield audit


def check_prefix(plan, old, current, audit, variant):
    key = plan['security_id']
    old = old['ledger']
    stop = old['last_mark']
    for name in ('daily_common', 'orders_common', 'fills_common'):
        date_key = (lambda row: row['date']) if name == 'daily_common' else (lambda row: row[0])
        assert old[name] == [row for row in current[name] if date_key(row) <= stop], name
    assert all(fill[1] != key or fill[0] <= stop for fill in current['fills_common'])
    if variant == 'price_only':
        assert not audit
        return
    term = plan['dividend']
    cash_days = [(term['ex_date'], 'DividendEntitlement'), (term['payable_date'], 'PayClaim')]
    expected = [action for stamp, action in cash_days if stamp <= current['last_mark']]
    assert [row['action'] for row in audit] == expected
    if audit:
        assert Fraction(audit[0]['cash_change_usd']) == 0
    if len(audit) == 2:
        assert Fraction(audit[0]['amount_usd']) == Fraction(audit[1]['amount_usd']) == Fraction(audit[1]['cash_change_usd'])
    assert all(Fraction(row['held_units']) == Fraction(old['stop']['held_units']) for row in audit)


def compare_cash(price, dividend, ex):
    first, second = [record['ledger'] for record in (price, dividend)]
    early = [[row for row in book['daily_common'] if row['date'] < ex] for book in (first, second)]
    assert early[0] == early[1]
    a, b = [next(row for row in book['daily_common'] if row['date'] == ex) for book in (first, second)]
    gross = Fraction(dividend['cash_journal'][0]['amount_usd'])
    assert Fraction(b['nav_usd']) - Fraction(a['nav_usd']) == gross
    assert Fraction(b['dividend_receivables_usd']) - Fraction(a['dividend_receivables_usd']) == gross
    assert a['settled_cash_usd'] == b['settled_cash_usd']
    final = Fraction(price['terminal_loss_usd']) - Fraction(dividend['terminal_loss_usd'])
    return {'conditional_cash_entitlement_usd': str(gross), 'terminal_nav_change_usd': str(final),
            'ex_date_receivable_only_and_same_prior_path': True}


def summarize(plan, frozen, output, receipt, thresholds, checkpoints, tail):
    prior = frozen['sensitivity']['separated']
    variants = {}
    for variant in plan['variants']:
        arms = {}
        for role, original in prior['arms'].items():
            weighted, cases = [], []
            for row in original['cases']:
                scenario = row['regime'], row['access'], role
                path = checkpoints.get((variant, *scenario))
                loss = row['loss_usd'] if path is None else unpack(path)['terminal_loss_usd']
                weight = Fraction(row['weight'])
                cases.append({**row, 'loss_usd': loss, 'source': 'R26' if path is None else 'post_hoc_HP',
                              'checkpoint_sha256': row['checkpoint_sha256'] if path is None else sha256(path.read_bytes()).hexdigest()})
                if loss is not None:
                    weighted.append((Fraction(loss), weight))
            mass = sum((weight for _, weight in weighted), Fraction(0))
            risks = {}
            if mass == 1:
                for level in thresholds:
                    var, es = tail(weighted, Fraction(level))
                    risks[level] = {'VaR_usd': str(var), 'ES_usd': str(es)}
            arms[role] = {'complete_mass': str(mass), 'unresolved_mass': str(1 - mass), 'cases': cases, 'tail': risks}
        control, candidate = [arms[role]['tail'] for role in prior['arms']]
        variants[variant] = {'arms': arms, 'candidate_minus_control': {
            level: {k: str(Fraction(candidate[level][k]) - Fraction(v)) for k, v in control[level].items()}
            for level in thresholds if level in control and level in candidate}}
    return {'receipt': receipt, 'R26_separated': prior, 'post_hoc': variants}


def run(args):
    annual = runpy.run_path(str(REPO / 'tools/s09/m04_annual_pair_2020.py'))
    plan, parent_plan = load_json(args.protocol), load_json(PARENT / 'protocol.json')
    annual['locked'](REPO / 'tools/s09/m04_annual_pair_2020.py', plan['parent_runner_sha256'])
    data = load_json(annual['locked'](args.market_input, args.market_sha))
    price_model = runpy.run_path(str(annual['locked'](args.price_model, parent_plan['price_model_sha256'])))
    calibration = load_json(annual['locked'](args.calibration, parent_plan['calibration_sha256']))
    tail = runpy.run_path(str(args.calibration.with_name('assess.py')))['tail']
    frozen, source, missing = validate_parent(annual, plan)
    *_, settings, rule, config, profile, tape, windows, rights, preds, benchmark, _clock, days, grid = annual['load_study'](parent_plan)
    variants = add_inputs(plan, tape, data, days)
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    receipt = {'protocol_sha256': annual['digest'](args.protocol), 'runner_sha256': annual['digest'](Path(__file__)),
               'market_input_sha256': args.market_sha, 'calibration_sha256': annual['digest'](args.calibration),
               'price_model_sha256': annual['digest'](args.price_model), 'python': platform.python_version(),
               'numpy': np.__version__, 'pandas': pd.__version__, 'scipy': scipy.__version__}
    annual['save'](output / 'receipt.json', receipt)
    ordinal = {day: i for i, day in enumerate(windows)}
    seeds = {day: parent_plan['evaluation_seed'] + parent_plan['evaluation_seed_stride'] * i for day, i in ordinal.items()}
    checkpoints, differences = {}, {}
    start_all = perf_counter()
    for regime in calibration['regimes']:
        name = str(regime['id'])
        original_targets = load_json(source / f'regime_{name}-progress.json')['designs']
        clocks = rule['historical_sessions']
        prices, models, market = price_model['replace_market'](variants['price_only'], windows, days, benchmark, regime,
                                                                 clocks, 5, calibration['access_return_threshold'])
        scenario = annual['states_for'](prices['published'], parent_plan, True)['separated_1']
        scenarios = {'price_only': scenario, 'price_and_dividend': (scenario[0], variants['price_and_dividend'][1], *scenario[2:])}
        assert scenarios['price_only'][7] == scenarios['price_and_dividend'][7]
        with tempfile.TemporaryDirectory() as temp, localcontext() as money, threadpool_limits(limits=1):
            money.prec = 40
            memo = {}

            @lru_cache(maxsize=2)
            def design(day):
                if day not in memo:
                    seed = parent_plan['selection_seed'] + ordinal[day]
                    names, history, law, covariance, targets, factors, token, details = annual['paired_design'](
                        models[day], rule, config, seed, preds[day],
                    )
                    original = original_targets[str(day)]
                    assert token == original['draws_sha256'] and details == original['targets'], (name, day)
                    path = Path(temp) / f'{day}.npy'
                    np.save(path, factors, allow_pickle=False)
                    memo[day] = names, history, law, covariance, targets, path, token
                    if len(memo) % 2 == 0:
                        annual['save'](output / f'regime_{name}-progress.json', {
                            'receipt': receipt, 'designs_matched': [str(d) for d in sorted(memo)],
                        })
                        print(f'{name} matched {len(memo)}/{len(windows)} archived signal designs', flush=True)
                names, history, law, covariance, targets, path, token = memo[day]
                return names, history, law, covariance, targets, np.load(path, mmap_mode='r'), token

            with pair.policies(profile, config), rights.adapt():
                for role in parent_plan['forecast_roles']:
                    records = {}
                    for variant, new_tape in scenarios.items():
                        case = (name, 'separated_1', role)
                        path = output / f'regime_{name}-{role}-{variant}.json.gz'
                        record = annual['read_checkpoint'](path, receipt)
                        if record is None:
                            try:
                                begin = perf_counter()
                                with cash_journal(plan) as audit:
                                    result = pair.gate.ledger_case(role, new_tape, settings, design, seeds.__getitem__, grid, config, profile)
                                accounted = [row['date'] for row in result[2]]
                                complete = (accounted == days and len(result[3]) == parent_plan['decisions']
                                            and result[0][0]['unknown'] is None and Fraction(result[1]['maximum_nav_error_usd']) == 0)
                                ledger = json.loads(annual['payload'](pair.development.compact_case(result, accounted)))
                                check_prefix(plan, missing[case], ledger, audit, variant)
                                loss = Fraction(result[2][0]['nav_usd']) - Fraction(result[2][-1]['nav_usd']) if complete else None
                                record = {'receipt': receipt, 'regime': name, 'forecast': role, 'variant': variant,
                                          'status': 'complete' if complete else 'incomplete', 'terminal_loss_usd': None if loss is None else str(loss),
                                          'market': market, 'cash_journal': audit, 'ledger': ledger, 'runtime_seconds': perf_counter() - begin}
                                annual['save'](path, record)
                                print(f'{path.name}: {record["status"]}, {len(accounted)} marks, {record["runtime_seconds"]:.2f} s', flush=True)
                            except Exception as error:
                                annual['save_failure'](output, path.stem, receipt, error)
                                print(f'{path.name}: {type(error).__name__}: {error}', flush=True)
                                continue
                        records[variant] = record
                        checkpoints[(variant, *case)] = path
                    if len(records) == 2 and all(r['status'] == 'complete' for r in records.values()):
                        differences[f'{name}/{role}'] = compare_cash(records['price_only'], records['price_and_dividend'], plan['dividend']['ex_date'])
                    report = summarize(plan, frozen, output, receipt, parent_plan['tail_levels'], checkpoints, tail)
                    annual['save'](output / 'summary.json', {**report, 'cash_comparisons': differences, 'wall_seconds': perf_counter() - start_all})
    if len(differences) != len(missing):
        raise SystemExit('Post hoc replay is incomplete; see preserved checkpoints and failures')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--protocol', type=Path, default=STUDY / 'protocol.json')
    parser.add_argument('--market-input', type=Path, default=STUDY / 'market_input.json')
    parser.add_argument('--market-sha', required=True)
    parser.add_argument('--calibration', type=Path, default=MARKET / 'calibration.json')
    parser.add_argument('--price-model', type=Path, default=MARKET / 'price_model.py')
    parser.add_argument('--output', type=Path, default=STUDY / 'checkpoints')
    run(parser.parse_args())


if __name__ == '__main__':
    main()
