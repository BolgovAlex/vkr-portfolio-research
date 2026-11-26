"""Номинальный расчет одного рыночного режима и общей матрицы отказов М05."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import Decimal as D, localcontext
from functools import lru_cache
from fractions import Fraction
from hashlib import sha256
import json
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

import price_model
from assess import study_spec
from research.algorithm_growth.round9.m05 import replay as paired
from research.algorithm_growth.round10.m05.year_end_2021 import run as year


HERE = Path(__file__).resolve().parent
GATE, DEVELOPMENT, STRESS = paired.gate, paired.development, paired.stress


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def bounded_orders(profile, config, sessions, cap, native_grid):
    hooks = {tuple(native_grid[i:]): DEVELOPMENT.schedule_hook(profile, config, sessions, {})
             for i in range(len(native_grid))}

    def choose(context, profile_arg, config_arg, method, held, prices, nav, cash, fee, band, grid, seed):
        raw = context[4][method]
        allowed = tuple(fraction for fraction in grid
                        if sum(D(str(fraction * value)) for value in raw) <= cap)
        assert allowed and allowed[-1] == 0
        return hooks[allowed](context, profile_arg, config_arg, method, held, prices, nav, cash, fee, band,
                              allowed, seed)
    return choose


def prefix(trace, boundary):
    return ([row for row in trace['orders_common'] if row[0] < boundary],
            [row for row in trace['fills_common'] if row[0] < boundary],
            [row for row in trace['daily_common'] if row['date'] < boundary])


def summarize(account, chronology, initial, cap, denied, execution):
    packed = paired.pack(account, chronology, initial)
    trace = packed['trace']
    daily = trace['daily_common']
    # Store measurable portfolio exposures separately from the target ceiling.
    shares = [D(row['marked_positions_usd']) / D(row['nav_usd']) for row in daily[1:]]
    final = daily[-1]
    final_nav = D(final['nav_usd'])
    final_equity = D(final['marked_positions_usd'])
    assert sum(D(final[field]) for field in ('settled_cash_usd', 'unsettled_sales_usd',
               'dividend_receivables_usd', 'marked_positions_usd')) == final_nav
    targets = [sum(D(value) for value in decision['target_weight_after_gate'].values())
               for decision in trace['decisions'].values()]
    assert max(targets, default=D(0)) <= cap
    fills = trace['fills_common']
    assert not {(str(day), issue) for day, issue, *_ in fills} & denied
    blocked = Counter('buy' if D(qty) > 0 else 'sell'
                      for day, rows in trace['orders_common'] for issue, qty, _ in rows
                      if (execution[day], issue) in denied)
    return {
        'complete': packed['complete'], 'marks': len(daily), 'signals': len(trace['decisions']),
        'last_mark': packed['last_mark'], 'stop': trace['stop'],
        'loss_usd': packed['terminal_loss_usd'], 'nav_usd': str(final_nav),
        'retained_equity_usd': str(final_equity), 'fees_usd': trace['fees_on_common_dates_usd'],
        'average_realized_share': str(sum(shares) / len(shares)) if shares else None,
        'maximum_realized_share': str(max(shares)) if shares else None,
        'terminal_realized_share': str(final_equity / final_nav),
        'maximum_target_share': str(max(targets, default=D(0))),
        'blocked_orders': {'buy': blocked['buy'], 'sell': blocked['sell']},
        'orders': sum(len(rows) for _, rows in trace['orders_common']), 'fills': len(fills),
        'first_orders_sha256': digest(trace['orders_common'][0]),
        'trace_sha256': digest(trace),
    }, trace


def native_inputs(origin, final, rule):
    if origin == date(2020, 12, 31):
        source, windows = year.source_tape(origin, final, rule)
        supported, rights, _ = year.source_rights(source)
        return supported, windows, rights, year
    from research.algorithm_growth.round10.m05 import replay as wide

    settings = paired.load_json(wide.PROTOCOL)
    boundary = date.fromisoformat(settings['released_marks_last_original_overlay_session'])
    supported, windows, rights, _ = wide.early_inputs(origin, final, boundary, rule)
    return supported, windows, rights, wide


def run(regime, output, transfer_path=None, origin_override=None):
    protocol, protocol_hash = study_spec(transfer_path, origin_override)
    origin, final = map(date.fromisoformat, (protocol['origin'], protocol['terminal']))
    initial = D(protocol['initial_usd'])
    price_plan = price_model.load_plan()
    history, source_hash = price_model.benchmark(price_plan)
    calibrated = price_model.calibration(price_plan, history, source_hash)
    calibration = HERE / 'calibration.json'
    assert sha256(calibration.read_bytes()).hexdigest() == protocol['market_calibration_sha256']
    assert calibrated == json.loads(calibration.read_text())

    settings, config, rule, gate = STRESS.annual.execution_settings(paired.load_json(STRESS.PROTOCOL))
    dates = STRESS.annual.exchange_dates(origin, protocol['sessions'], 0)
    assert dates[-1] == final and len(dates) == 253
    supported, windows, rights, source_module = native_inputs(origin, final, rule)
    native, settings = GATE.through(supported, {**settings, 'first_session': str(origin)}, final)
    assert list(native[3]) == list(dates) and set(native[2]) == set(windows)
    assert D(str(settings['commission_bps_per_side'])) == D(protocol['commission_bps'])
    executions = {str(signal): pd.Timestamp(frame.next_scheduled_session.iloc[0]).date()
                  for signal, frame in sorted(native[2].items())}
    selected = [list(executions.values())[i - 1] for i in protocol['execution_ordinals']]
    assert selected == sorted(set(selected)) and len(executions) == protocol.get('scheduled_decisions', 12)
    common = set.intersection(*({issue for day, issue in native[7] if day == t} for t in selected))
    assert common

    market_case = calibrated['regimes'][regime]
    markets, models, receipt = price_model.replace_market(native, windows, dates, history, market_case,
        rule['historical_sessions'], price_plan['access_rolling_sessions'], calibrated['access_return_threshold'])
    base = markets[price_model.ACCESS[0]]
    masks = {case: {(selected[i - 1], issue) for i in indices for issue in common}
             for case, indices in protocol['access'].items()}
    tapes = {case: (*base[:7], base[7] - mask, *base[8:]) for case, mask in masks.items()}
    chronological = [str(day) for day in dates]
    index = {day: i for i, day in enumerate(windows)}
    seeds = {day: gate['evaluation_seed'] + 100 * i for day, i in index.items()}

    output.parent.mkdir(parents=True, exist_ok=True)
    rows, retries = {}, []
    report = {
        'protocol_sha256': protocol_hash, 'mode': regime,
        'market': {'weight': market_case['weight'], 'terminal_gross': receipt['modeled_terminal_gross'],
                   'scale_terminal': receipt['scale_terminal']},
        'scheduled_exec': {s: str(t) for s, t in executions.items()},
        'initial_trade_keys': len(native[7]), 'common_issue_count': len(common),
        'common_issue_ids_sha256': digest(sorted(common)),
        'masks': {case: {'dates': [str(t) for t in sorted({day for day, _ in mask})],
                        'keys': len(mask)} for case, mask in masks.items()},
        'source_sha256': {'SPY': source_hash, 'ledger_gate': sha256(Path(GATE.__file__).read_bytes()).hexdigest(),
                          'development': sha256(Path(DEVELOPMENT.__file__).read_bytes()).hexdigest(),
                          'nominal_year': sha256(Path(source_module.__file__).read_bytes()).hexdigest()},
        'results': rows, 'prefix_checks': 0, 'retries': retries,
    }
    with localcontext() as money, threadpool_limits(limits=1), TemporaryDirectory() as temporary:
        money.prec = 40
        designs = {}

        @lru_cache(maxsize=2)
        def target(day):
            if day not in designs:
                print(f"Режим {regime}, расчет целей на {day}", flush=True)
                names, seen, law, covariance, targets, factors, token = year.retry_certified_design(
                    models[day], rule, config, gate['selection_seed'] + index[day], retries)
                path = Path(temporary) / f'{day}.npy'
                np.save(path, factors, allow_pickle=False)
                designs[day] = (names, seen, law, covariance, targets, path, token)
            names, seen, law, covariance, targets, path, token = designs[day]
            return names, seen, law, covariance, targets, np.load(path, mmap_mode='r', allow_pickle=False), token

        with rights.adapt(), patch.object(GATE, 'ORIGIN', origin), patch.object(
                GATE, 'independent_assess', DEVELOPMENT.active_independent_assess):
            for label, spec in protocol['profiles'].items():
                profile = config['profiles'][label]
                assert Fraction(str(profile['var_confidence'])) == Fraction(spec['confidence'])
                assert D(str(profile['annual_loss_limit'])) * initial == D(spec['loss_limit_usd'])
                for method in protocol['methods']:
                    for number in protocol['ceiling_percent']:
                        cap = D(number) / 100
                        choose = bounded_orders(profile, config, {seed: day for day, seed in seeds.items()}, cap, gate['grid'])
                        key = f'{label}/{method}/{number}'
                        rows[key], traces = {}, {}
                        with patch.object(GATE, 'choose_orders', choose):
                            for case, tape in tapes.items():
                                if cap == 0 and case != 'base':
                                    assert rows[key]['base']['orders'] == 0 and rows[key]['base']['fills'] == 0
                                    rows[key][case], traces[case] = rows[key]['base'], traces['base']
                                else:
                                    account = GATE.ledger_case(method, tape, settings, target, seeds.__getitem__,
                                                               gate['grid'], config, profile)
                                    mask = {(str(t), issue) for t, issue in masks[case]}
                                    rows[key][case], traces[case] = summarize(account, chronological, initial, cap, mask,
                                                               {s: str(t) for s, t in executions.items()})
                        for left, right in combinations(tapes, 2):
                            divergence = min(day for day, _ in masks[left] ^ masks[right])
                            assert prefix(traces[left], str(divergence)) == prefix(traces[right], str(divergence))
                            report['prefix_checks'] += 1
                        print(regime, key, {case: row['loss_usd'] for case, row in rows[key].items()}, flush=True)
                        pending = output.with_suffix('.partial')
                        pending.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + '\n')
                        pending.replace(output)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--regime', required=True, type=int, choices=range(3))
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--transfer', type=Path)
    parser.add_argument('--origin')
    args = parser.parse_args()
    run(args.regime, args.out, args.transfer, args.origin)
