"""Replay paired model and order-policy changes on the frozen 2020 S04 ledger."""

import argparse
import dataclasses
from datetime import date
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version

import numpy as np

from research.mop_dynamic_policy.ledger_smoke.run import D, frozen_receipts, replay_targets
from research.mop_dynamic_policy.order_policy.policy import choose_order_package
from research.mop_dynamic_policy.scenarios import build_scenarios
from tools.s07.allocation import solve_allocation
from tools.s09 import conditional_path_2020 as s09, released_2020_crosscheck as released, wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json


HERE = Path(__file__).resolve().parent
FORECAST = HERE.parent / 'nominal_forecast_tape/result.json'
RANKS = HERE.parent / 'monthly_rank_tape/result.json'
END = date(2020, 12, 31)
PREFIX = date(2020, 2, 3)
BRANCHES = {
    'historical_standard': ('history', 'kelly', False),
    'boosted_standard': ('boosted_market', 'kelly', False),
    'boosted_risk': ('boosted_market', 'kelly', True),
    'markowitz_standard': ('history', 'markowitz', False),
    'hold_cash': ('history', 'cash', False),
}


def study_scenarios():
    forecasts, ranks = load_json(FORECAST), load_json(RANKS)
    if forecasts['input_sha256']['result.json'] != file_info(RANKS)['sha256']:
        raise ValueError('Месячный прогноз рассчитан с другим источником рангов')
    result = {}
    for key, forecast in forecasts['signals'].items():
        rank = ranks['signals'][key]
        if forecast['ids'] != rank['ids'] or forecast['last_train_exit'] >= key:
            raise ValueError(f'Нарушена общая поддержка или зрелость {key}')
        probability = np.full(rank['matched'], rank['probability_per_row'])
        scenario_ranks = np.asarray(rank['ranks'])
        result[date.fromisoformat(key)] = (
            tuple(forecast['ids']), probability,
            {name: build_scenarios(scenario_ranks, np.asarray(values), left_scale=1)
             for name, values in forecast['forecasts'].items()},
        )
    return result


def state_scenarios(law, name, held):
    ids, probabilities, matrices = law
    returns = matrices[name]
    extra = sorted(held.keys() - set(ids))
    caps = np.r_[np.full(len(ids), 0.1), np.zeros(len(extra))]
    all_returns = np.column_stack((returns, np.repeat(returns.min(axis=1, keepdims=True), len(extra), axis=1)))
    return (*ids, *extra), probabilities, all_returns, caps


def run_branch(name, spec, study, inputs, settings, *, objective_slippage_bps=None):
    forecast, method, with_risk = spec
    fee_rate = float(D(settings['commission_bps_per_side']) / D(10000))

    def allocate(day, held, prices, nav, cash):
        universe, probabilities, returns, caps = state_scenarios(study[day], forecast, held)
        current = [float(held.get(key, D(0)) * prices[key] / nav) for key in universe]
        allocation = solve_allocation(method, returns, probabilities, max_weight=caps, max_risky_weight=0.8,
                                      gamma=3.0, current_weights=current, fee_rate=fee_rate)
        if not allocation.success:
            raise ValueError(f'{day}, {name}: {allocation.status} {allocation.message}')
        return dict(zip(universe, allocation.weights, strict=True))

    def package(day, held, prices, nav, cash, fee, orders):
        universe, probabilities, returns, _ = state_scenarios(study[day], forecast, held)
        options = {} if objective_slippage_bps is None else {'objective_slippage_bps': objective_slippage_bps}
        decision = choose_order_package(universe, returns, probabilities, [held.get(key, D(0)) for key in universe],
                                        [prices[key] for key in universe], nav, cash, fee, orders, **options)
        selected = tuple((key, D(quantity), limit) for key, quantity, limit in decision.selected.orders)
        audit = {
            'selected': decision.selected.name, 'risk_breach': decision.risk_breach, 'rejected': decision.rejected,
            'candidates': [{
                field: value for field, value in dataclasses.asdict(item).items()
                if field not in ('worst_terminal_nav', 'full_fill_terminal_nav')
            } for item in decision.packages],
        }
        return selected, audit

    trace, accounting, reconciled, signals = replay_targets(inputs, settings, allocate, name=name,
                                                            package_policy=package if with_risk else None)
    summary, batches, fills, _ = trace
    if summary['unknown'] or len(reconciled) != len(inputs[3]) or list(signals) != list(inputs[2]):
        raise RuntimeError(f'{name}: неполный счет до {settings["last_session"]}, {summary["unknown"]}')
    by_day = {row['date']: row for row in reconciled}
    for day, state in signals.items():
        for field in ('unsettled_sales_usd', 'dividend_receivables_usd'):
            if state[field] != by_day[day][field]:
                raise ValueError(f'{day}: независимый учет {field} расходится')
    navs = [float(row['nav_usd']) for row in reconciled]
    nav = np.array(navs)
    trade_dollars = sum(abs(quantity) * price for _, _, quantity, price, _ in fills)
    return {
        'forecast': forecast,
        'method': method,
        'order_policy': 'risk' if with_risk else 'standard',
        'accounting': accounting,
        'summary': {
            'sessions': len(reconciled), 'terminal_nav_usd': reconciled[-1]['nav_usd'],
            'log_growth': round(float(np.log(nav[-1] / nav[0])), 12),
            'maximum_drawdown': round(float((1 - nav / np.maximum.accumulate(nav)).max()), 12),
            'commissions_usd': sum(fill[-1] for fill in fills),
            'submitted_lines': sum(len(orders) for _, _, orders in batches),
            'filled_lines': len(fills), 'traded_notional_over_mean_nav': round(float(trade_dollars) / nav.mean(), 12),
        },
        'signals': {str(day): state for day, state in signals.items()},
        'submitted': batches,
        'fills': fills,
        'daily': reconciled,
    }


def verify_prefix(full, prefix):
    for field in ('signals', 'submitted', 'fills', 'daily'):
        before, after = prefix[field], full[field]
        if isinstance(before, dict):
            matches = all(after[key] == value for key, value in before.items())
        else:
            matches = after[:len(before)] == before
        if not matches:
            raise ValueError(f'Префикс счета изменился после добавления будущих дней, {field}')


def common_inputs(end=END):
    plan = load_json(s09.PROTOCOL)
    settings_file, rule_file = (ROOT / plan[key] for key in ('s04_protocol', 's06_protocol'))
    settings = load_json(settings_file)
    inputs, windows = gate.shared_inputs(settings, load_json(rule_file), end)
    inputs, settings = gate.through(inputs, settings, end)
    return inputs, settings, windows, settings_file, rule_file


def run():
    study = study_scenarios()
    inputs, settings, windows, settings_file, rule_file = common_inputs()
    prefix_inputs, prefix_settings = gate.through(inputs, settings, PREFIX)
    if list(study) != list(inputs[2]) or any(set(data[0]) - set(windows[day][0]) for day, data in study.items()):
        raise ValueError('Целевой состав не задан на общем номинальном входе')
    results = {}
    for name, spec in BRANCHES.items():
        full = run_branch(name, spec, study, inputs, settings)
        prefix = run_branch(name, spec, study, prefix_inputs, prefix_settings)
        verify_prefix(full, prefix)
        results[name] = full | {'prefix_summary': prefix['summary']}
    return {
        'code': file_info(Path(__file__)),
        'protocol': file_info(HERE / 'PROTOCOL.md'),
        'inputs': frozen_receipts((FORECAST, RANKS, s09.PROTOCOL, settings_file, rule_file, *inputs[-1],
                                   released.ADMISSIONS, released.BARS, released.WINDOWS, released.MANIFEST)),
        'runtime': {'python': python_version(), **{name: version(name) for name in ('numpy', 'pandas', 'pyarrow', 'scipy', 'threadpoolctl')}},
        'branches': results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    content = json.dumps(run(), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Независимо пересчитанный денежный счет расходится с result.json\n')
        print('Все пять денежных книг и первые два сигнала совпали')
    else:
        args.output.write_text(content, encoding='utf-8')


if __name__ == '__main__':
    main()
