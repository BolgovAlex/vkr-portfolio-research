"""Повтор условной истории 2020 с фиксированными равными весами"""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from decimal import Decimal as D, localcontext
from hashlib import file_digest, sha256
from io import StringIO
import json
from pathlib import Path
import platform

import numpy as np
import pandas as pd
import pyarrow
import scipy

from tools.s09 import conditional_path_2020 as original


ARTIFACTS = original.OUT / 'equal_control'


def verified_inputs(plan):
    root = original.ROOT
    evidence = original.load_json(original.OUT / 'result.json')
    frozen = {row['path']: row['sha256']
              for group in ('inputs', 'code', 'outputs') for row in evidence[group]}
    for path, digest in plan['source_sha256'].items():
        if path in frozen:
            assert frozen[path] == digest, path
        frozen[path] = digest
    for path, digest in frozen.items():
        with (root / path).open('rb') as stream:
            assert file_digest(stream, 'sha256').hexdigest() == digest, path
    assert evidence['status'] == 'complete' and not evidence['reserved_outcomes_read']
    return evidence, frozen


def read_rows(name):
    with (original.OUT / name).open(newline='', encoding='utf-8') as stream:
        return list(csv.DictReader(stream))


def fit_equal(plan, original_plan, inputs):
    rule = original.load_json(original.ROOT / original_plan['s06_protocol'])
    end = original_plan['last_price_history_date']
    calendar, roster, history, _ = original.s06_scenarios.load_frozen_inputs(
        {**rule, 'development_end': end}
    )
    assert history.index.max() == pd.Timestamp(plan['last_signal']) == pd.Timestamp(end)
    assert rule['historical_sessions'] == 253
    controls = set(plan['comparison_cases'])
    archived = defaultdict(set)
    for row in read_rows('weights.csv'):
        if row['case'] in controls:
            archived[row['case'], row['signal_date']].add(row['security_id'])
    decisions = inputs[2]
    assert set(archived) == {(case, day.isoformat()) for case in controls for day in decisions}

    weight = D(plan['target_per_name'])
    assert weight * plan['names'] == D(plan['stock_target'])
    fitted, first_prefix = {}, True
    for day, signal in decisions.items():
        period = calendar.loc[:str(day), 'daily_bar_available_at_utc'].tail(rule['historical_sessions'])
        assert len(period) == 253 and period.le(signal.signal_at_utc.min()).all()
        roster_now = roster.loc[roster.signal_date.eq(str(day)), ['security_id', 'provider_ticker']]
        names, past = original.past_roster(signal, roster_now, history, day, 253, 'low_volatility', plan['names'])
        assert len(set(names)) == 16
        assert all(set(names) == archived[case, day.isoformat()] for case in controls)

        prefix_names, prefix = original.past_roster(signal, roster_now, history.loc[:str(day)], day,
                                                    253, 'low_volatility', plan['names'])
        assert names == prefix_names
        np.testing.assert_array_equal(past, prefix)
        if first_prefix:
            first_prefix = False
            mutated = history.copy()
            mutated.loc[mutated.index > str(day), :] = -1
            changed_names, changed_past = original.past_roster(
                signal, roster_now, mutated, day, 253, 'low_volatility', plan['names'],
            )
            assert names == changed_names
            np.testing.assert_array_equal(past, changed_past)

        fitted[day] = {'ids': names, 'weights': np.full(plan['names'], float(weight))}
    assert len(fitted) == plan['signals']
    return fitted


def metrics(rows, fills, capital, fee_rate, dates):
    assert [str(row['date']) for row in rows] == dates
    assert D(rows[0]['nav_usd']) == capital
    peak, worst_drawdown = capital, D(0)
    for row in rows:
        nav = D(row['nav_usd'])
        pieces = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')
        assert nav > 0 and D(row['settled_cash_usd']) >= 0
        assert nav == sum(D(row[key]) for key in pieces), row['date']
        peak = max(peak, nav)
        worst_drawdown = max(worst_drawdown, D(1) - nav / peak)
    fees, notional = D(0), D(0)
    for fill in fills:
        amount = abs(D(fill['quantity'])) * D(fill['price_usd'])
        assert fee_rate * amount == D(fill['fee_usd']), fill
        notional += amount
        fees += D(fill['fee_usd'])
    return {
        'terminal_nav_usd': nav, 'net_log_growth': (nav / capital).ln(), 'fees_usd': fees,
        'traded_notional_usd': notional, 'turnover_on_initial_capital': notional / capital,
        'maximum_drawdown': worst_drawdown,
    }


def assert_reported(metrics_row, receipt):
    for key in ('terminal_nav_usd', 'fees_usd', 'traded_notional_usd', 'maximum_drawdown'):
        assert metrics_row[key] == D(receipt[key]), key


def csv_payload(rows):
    stream = StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def calculate(plan, protocol_sha):
    evidence, inputs_sha = verified_inputs(plan)
    root = original.ROOT
    base = original.load_json(original.PROTOCOL)
    settings = original.load_json(root / base['s04_protocol'])
    config = original.load_json(root / base['path_protocol'])
    for key in ('first_session', 'last_signal', 'last_session', 'initial_capital_usd',
                'commission_bps_per_side', 'limit_band'):
        assert settings[key] == plan[key]
    assert D(settings['cash_interest_rate']) == 0
    assert D(str(config['max_equity_fraction'])) == D(plan['stock_target'])
    assert D(plan['target_per_name']) <= D(str(config['max_name_fraction']))
    assert config['fee_bps_per_trade_side'] == int(plan['commission_bps_per_side'])
    assert base['name_count'] == plan['names'] == 16 and plan['decision_frequency'] == 'monthly'
    assert evidence['data_period'] == [plan['first_session'], plan['last_session']]

    inputs, _, _ = original.joint.study_inputs(settings)
    dates = [day.isoformat() for day in inputs[3]]
    assert len(set(dates)) == len(dates) == plan['daily_marks'] == 254
    assert dates == sorted(dates) and [dates[0], dates[-1]] == evidence['data_period']
    fitted = fit_equal(plan, base, inputs)
    case = {'name': plan['case'], 'allocation': 'equal_weight', 'frequency': 'monthly'}
    profile = config['profiles'][base['common_profile']]
    with localcontext() as context:
        context.prec = 40
        trace, checks, daily, _, targets = original.replay(case, fitted, inputs, settings, config, profile)
        if trace[0]['unknown'] is not None:
            raise ValueError(f'Условный счет остановился: {trace[0]["unknown"]}')
        assert len(trace[1]) == checks['independent_signal_batches'] == plan['signals']
        assert len(daily) == checks['independent_daily_nav_marks'] == 254
        assert D(checks['maximum_nav_error_usd']) == 0
        assert len(targets) == plan['signals'] * plan['names']
        assert all(D(row['target_weight']) == D(plan['target_per_name']) for row in targets)

        shock_day, shock_key = next(row[:2] for row in trace[2] if row[2] > 0)
        altered, *_ = original.replay(case, fitted, inputs, settings, config, profile,
                                      mutation=(shock_day, shock_key))
        assert altered[1][0] == trace[1][0]
        for index in (1, 2, 3):
            assert [row for row in altered[index] if row[0] < shock_day] == [
                row for row in trace[index] if row[0] < shock_day
            ]
        assert all(row[:2] != (shock_day, shock_key) for row in altered[2])

        orders = [{'signal_date': day, 'security_id': key, 'quantity': size, 'limit_usd': limit}
                  for day, _, batch in trace[1] for key, size, limit in batch]
        fill_keys = ('date', 'security_id', 'quantity', 'price_usd', 'fee_usd')
        fills = [dict(zip(fill_keys, row, strict=True)) for row in trace[2]]
        capital = D(plan['initial_capital_usd'])
        fee_rate = D(plan['commission_bps_per_side']) / 10000
        equal = metrics(daily, fills, capital, fee_rate, dates)
        assert_reported(equal, checks)

        saved_daily, saved_fills = read_rows('daily.csv'), read_rows('fills.csv')
        benchmark_results = {}
        for label in plan['comparison_cases']:
            prior = metrics([row for row in saved_daily if row['case'] == label],
                            [row for row in saved_fills if row['case'] == label], capital, fee_rate, dates)
            assert_reported(prior, evidence['runs'][label]['independent_reconciliation'])
            benchmark_results[label] = prior
        comparison = [
            {'benchmark': label, **{f'equal_minus_{key}': equal[key]-previous[key] for key in equal}}
            for label, previous in benchmark_results.items()
        ]

    csvs = {name: csv_payload(rows) for name, rows in (
        ('daily.csv', daily), ('orders.csv', orders), ('fills.csv', fills),
        ('weights.csv', targets), ('comparison.csv', comparison),
    )}
    report = {
        'experiment': plan['id'], 'protocol_sha256': protocol_sha,
        'script_sha256': sha256(Path(__file__).read_bytes()).hexdigest(),
        'frozen_source_sha256': inputs_sha,
        'environment': {'python': platform.python_version(), 'pandas': pd.__version__, 'pyarrow': pyarrow.__version__,
                        'numpy': np.__version__, 'scipy': scipy.__version__},
        'full_common_calendar': dates,
        'metrics': {plan['case']: equal, **benchmark_results},
        'engine': trace[0], 'independent_reconciliation': checks,
        'roster_as_of_prefix_checks': len(fitted), 'archived_controls_with_same_roster': plan['comparison_cases'],
        'future_mutation': {'date': str(shock_day), 'security_id': shock_key,
                            'prior_orders_marks_and_fills_unchanged': True, 'original_fill_removed': True},
        'yearly_adaptive_var': None, 'strict_execution_certified': False, 'reserved_outcomes_read': False,
        'output_sha256': {name: sha256(content).hexdigest() for name, content in csvs.items()},
    }
    return {**csvs, 'result.json': (json.dumps(report, indent=2, default=str) + '\n').encode()}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--artifact-dir', type=Path, default=ARTIFACTS)
    args = parser.parse_args()
    protocol_bytes = (args.artifact_dir / 'protocol.json').read_bytes()
    outputs = calculate(json.loads(protocol_bytes), sha256(protocol_bytes).hexdigest())
    for name, expected in outputs.items():
        path = args.artifact_dir / name
        if args.check:
            assert path.read_bytes() == expected, name
        else:
            path.write_bytes(expected)
    result = json.loads(outputs['result.json'])
    print(json.dumps(result['metrics'], indent=2, ensure_ascii=False))
    print('Сверены 254 дневные оценки и 12 пакетов заявок', flush=True)


if __name__ == '__main__':
    main()
