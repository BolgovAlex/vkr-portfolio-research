"""Replay the M03 policies for a year of conditional, joint scenario prices."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import localcontext
from functools import lru_cache
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s08 import risk
from tools.s09 import m03_wide_development as development
from tools.s09 import wide_2020_risk_gate as gate
from tools.s09.wide_2020_first_trade import ledger_hash
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/completion/m05_policy_year'
PROTOCOL = OUT / 'protocol.json'
METHODS = development.METHODS
MARK = gate.replay.joint.MARK
SIGNAL_MARK = 'close_nominal_candidate_usd'
D = gate.D


@dataclass(frozen=True)
class Scenario:
    prices: np.ndarray
    events: dict
    starts: tuple


def draw_scenario(source, starts, width, dates):
    """Copy synchronized raw price moves and observed cash episodes without replaying prior prices."""
    prices = np.empty((len(starts) * width + 1, len(source.names)))
    prices[0] = source.origin_levels
    index = {key: number for number, key in enumerate(source.names)}
    by_day = defaultdict(list)
    for event in source.events:
        by_day[event.ex_index].append(event)
    events = {}
    for block, start in enumerate(starts):
        for offset in range(1, width + 1):
            step = block * width + offset
            observed = start + offset
            before, after = source.prices[observed - 1:observed + 1]
            prices[step] = prices[step - 1] * (after / before)
            for item in by_day[observed]:
                key = item.key
                column = index[key]
                amount = D(item.amount) * D(str(prices[step - 1, column] / before[column]))
                # Ledger input uses cents for marked quotes and retains sub-cent cash
                # entitlement amounts. The same cash enters the realized TR update.
                credit = dates[step + item.pay_lag]
                events.setdefault(dates[step], {})[key] = SimpleNamespace(
                    security_id=key, basis_failure=False, cash_failure=False, split_ratio=1,
                    cash_usd=amount, payable_on=pd.Timestamp(credit), event_evidence=item.evidence,
                )
    prices = np.round(prices, 2)
    if not np.isfinite(prices).all() or (prices <= 0).any():
        raise ValueError('missing or nonpositive nominal quote in scenario')
    return Scenario(prices, events, tuple(map(int, starts)))


def exchange_dates(origin, horizon, extra):
    frame = pd.read_csv(gate.replay.s06_scenarios.CALENDAR, usecols=['date'])
    result = tuple(pd.to_datetime(frame.loc[frame.date.ge(origin.isoformat()), 'date']).dt.date.iloc[:horizon + extra + 1])
    if len(result) != horizon + extra + 1 or result[0] != origin or result != tuple(sorted(set(result))):
        raise ValueError('missing synthetic calendar coverage')
    return result


def month_ends(dates):
    return tuple(index for index, (day, next_day) in enumerate(zip(dates, dates[1:]))
                 if day.month != next_day.month or index == 0)


def policy_levels(source, scenario, dates):
    """Append simulated, realized total-return factors, used by the causal signal window."""
    levels = np.empty((len(dates) - 1, len(source.names)))
    cash = np.zeros(len(source.names))
    position = {key: column for column, key in enumerate(source.names)}
    level = source.history[-1]
    for index, day in enumerate(dates[1:], 1):
        cash.fill(0.)
        for key, event in scenario.events.get(day, {}).items():
            cash[position[key]] = float(event.cash_usd)
        level = level * ((scenario.prices[index] + cash) / scenario.prices[index - 1])
        levels[index - 1] = level
    return np.concatenate([source.history, levels])


@lru_cache(maxsize=1)
def released_sale_dates():
    fields = ['trade_date', 'standard_lag', 'candidate_first_open_with_proceeds']
    terms = pd.read_csv(gate.replay.ENGINE.RELEASES, usecols=fields)
    terms['trade_date'] = pd.to_datetime(terms.trade_date).dt.date
    terms['candidate_first_open_with_proceeds'] = pd.to_datetime(terms.candidate_first_open_with_proceeds).dt.date
    return terms.set_index('trade_date', verify_integrity=True)


def ledger_inputs(source, scenario, dates, settlement):
    trading = dates[:len(scenario.prices)]
    steps = month_ends(trading)
    months = {
        trading[index]: pd.DataFrame({
            'security_id': source.names, 'signal_date': pd.Timestamp(trading[index]),
            'next_scheduled_session': pd.Timestamp(trading[index + 1]),
            'signal_at_utc': pd.Timestamp(trading[index], tz='UTC') + timedelta(hours=23),
            SIGNAL_MARK: scenario.prices[index],
        }) for index in steps
    }
    marks = pd.DataFrame(
        {MARK: scenario.prices.reshape(-1), 'quote_status': 'conditional_synthetic_nominal_close'},
        index=pd.MultiIndex.from_product([pd.to_datetime(trading), source.names], names=['date', 'security_id']),
    )
    clocks = {day: pd.Timestamp(day, tz='UTC') + timedelta(hours=21) for day in trading}
    terms = released_sale_dates().loc[list(trading)]
    assert terms.standard_lag.eq(settlement).all()
    releases = terms.candidate_first_open_with_proceeds.to_dict()
    instruments = [gate.replay.ENGINE.ledger.Instrument(key, key) for key in source.names]
    tradable = {(day, key) for day in trading for key in source.names}
    return (marks, scenario.events, months, clocks, releases, {}, set(), tradable, instruments, ()), steps


def execution_settings(protocol):
    published = load_json(gate.replay.PROTOCOL)
    settings = load_json(ROOT / published['s04_protocol'])
    config = load_json(ROOT / published['path_protocol'])
    rule = load_json(ROOT / published['s06_protocol'])
    gate_protocol = load_json(gate.PROTOCOL)
    assert protocol['profiles'][0] == load_json(ROOT / 'research/completion/m03_long_common/protocol.json')['profile']
    assert protocol['horizon'] == config['sessions_per_year']
    return settings, config, rule, gate_protocol


def play_path(source, scenario, dates, protocol, settings, config, rule, gate_protocol,
              *, methods=METHODS, profiles=None, traces=False):
    inputs, steps = ledger_inputs(source, scenario, dates, protocol['settlement_sessions'])
    trading = dates[:len(scenario.prices)]
    history = policy_levels(source, scenario, trading)
    start_slots = dict(zip(inputs[2], steps, strict=True))
    signal_numbers = {day: number for number, day in enumerate(inputs[2])}
    seeds = {day: gate_protocol['evaluation_seed'] + 100 * number for day, number in signal_numbers.items()}
    account = {**settings, 'first_session': str(trading[0]), 'last_session': str(trading[-1]),
               'last_signal': str(max(inputs[2]))}
    size = rule['historical_sessions']

    @lru_cache(maxsize=None)
    def design_at(day):
        step = start_slots[day]
        return gate.design_for((source.names, history[step:step + size]), rule, config,
                               gate_protocol['selection_seed'] + signal_numbers[day])

    results = {}
    with localcontext() as precision, threadpool_limits(limits=1):
        precision.prec = 40
        for name in profiles or protocol['profiles']:
            profile = config['profiles'][name]
            schedule = development.schedule_hook(profile, config, {seed: day for day, seed in seeds.items()}, {})
            with patch.object(gate, 'ORIGIN', trading[0]), patch.object(gate, 'choose_orders', schedule), \
                    patch.object(gate, 'independent_assess', development.active_independent_assess):
                for method in methods:
                    result = gate.ledger_case(method, inputs, account, design_at, seeds.__getitem__,
                                              gate_protocol['grid'], config, profile)
                    trace, audit, daily, decisions = result
                    summary, orders, fills, marks = trace
                    nav = [float(row[1]) for row in marks]
                    completed = summary['unknown'] is None and [row[0] for row in marks] == list(trading)
                    if method == 'cash':
                        assert completed and not fills and all(value == float(account['initial_capital_usd']) for value in nav)
                    packed = {
                        'completed': completed, 'stop': summary['unknown'], 'nav_usd': nav,
                        'fees_usd': audit['fees_usd'], 'refusals': summary['refusals'],
                        'fills': len(fills), 'gate_outcomes': dict(Counter(row[1]['status'] for row in decisions.values())),
                        'max_independent_nav_error_usd': audit['maximum_nav_error_usd'],
                        'decisions': [
                            {'date': str(day), 'fixed_target_status': row[1]['status'],
                             'fraction': row[1]['submitted_fraction'], 'draw_digest': row[1]['selection_draws_sha256'],
                             'orders_digest': ledger_hash(orders[number])}
                            for number, (day, row) in enumerate(decisions.items())
                        ],
                    }
                    results.setdefault(name, {})[method] = result if traces else packed
    return results


def verify_future_execution(source, scenario, dates, protocol, settings, config, rule, gate_protocol):
    args = dates, protocol, settings, config, rule, gate_protocol
    profile = protocol['profiles'][0]
    pick = {'methods': ('markowitz',), 'profiles': (profile,), 'traces': True}
    baseline = play_path(source, scenario, *args, **pick)[profile]['markowitz']
    before = baseline[0]
    day, key = next((row[0], row[1]) for row in before[2] if row[2] > 0)
    changed = scenario.prices.copy()
    t, k = dates.index(day), source.names.index(key)
    changed[t, k] *= 1.20
    altered = play_path(source, replace(scenario, prices=changed), *args, **pick)[profile]['markowitz']
    after = altered[0]
    for index in (1, 2, 3):
        assert [row for row in before[index] if row[0] < day] == [row for row in after[index] if row[0] < day]
    assert all(row[:2] != (day, key) for row in after[2])
    for signal in baseline[3].keys() & altered[3].keys():
        if signal < day:
            assert baseline[3][signal][0] == altered[3][signal][0]
            assert baseline[3][signal][1]['selection_draws_sha256'] == altered[3][signal][1]['selection_draws_sha256']
    return {'date': day.isoformat(), 'security_id': key, 'price_multiplier': 1.20,
            'orders_preserved': True, 'prior_nav_preserved': True, 'prior_signal_draws_preserved': True}


def double_gap(source, dates, horizon):
    """Keep the simulated calendar and impose a deterministic market-wide adverse move."""
    steps = month_ends(dates[:horizon + 1])
    day = steps[2] + 1
    prices = np.broadcast_to(source.origin_levels, (horizon + 1, len(source.names))).copy()
    prices[day:] *= .75
    prices[day + 1:] *= 2 / 3
    return Scenario(np.round(prices, 2), {}, ()), [dates[day].isoformat(), dates[day + 1].isoformat()]


def report_sample(paths, protocol, config, initial):
    result = {}
    for profile_name in protocol['profiles']:
        profile = config['profiles'][profile_name]
        risk_config = risk.RiskConfig(initial, protocol['horizon'], profile['var_confidence'],
                                      initial * profile['annual_loss_limit'])
        losses = {}
        for method in METHODS:
            cases = [path['profiles'][profile_name][method] for path in paths]
            if any(not case['completed'] for case in cases):
                details = {'status': 'incomplete_years', 'complete_count': sum(row['completed'] for row in cases)}
            else:
                nav = [case['nav_usd'] for case in cases]
                losses[method] = initial - np.asarray(nav)[:, -1]
                details = risk.summarize_paths(nav, risk_config).to_dict()
                details['status'] = ('pointwise_limit_confirmed_in_this_scenario_sample'
                                     if isinstance(details['quantile_upper_one_sided'], float)
                                     and details['quantile_upper_one_sided'] <= risk_config.loss_limit
                                     else 'limit_not_confirmed_in_this_scenario_sample')
            result.setdefault(profile_name, {})[method] = details
        if len(losses) == len(METHODS):
            random = np.random.default_rng(protocol['bootstrap_seed'])
            indices = random.integers(len(paths), size=(protocol['bootstrap_paths'], len(paths)))
            alpha = risk_config.alpha

            def bootstrap_es(values):
                return np.array([risk.expected_shortfall(sample, alpha) for sample in values[indices]])

            reference = bootstrap_es(losses['markowitz'])
            result[profile_name]['paired_vs_monthly_markowitz'] = {
                name: {
                    'mean_loss_difference_usd': float(np.mean(losses[name] - losses['markowitz'])),
                    'es_difference_usd': (
                        risk.expected_shortfall(losses[name], alpha)
                        - risk.expected_shortfall(losses['markowitz'], alpha)),
                    'conditional_es_bootstrap_interval_usd': np.quantile(
                        bootstrap_es(losses[name]) - reference, [.025, .975]).tolist(),
                } for name in ('kelly', 'markowitz_quarterly')
            }
    return result


def run():
    from tools.s09 import m05_joint_tape

    protocol = load_json(PROTOCOL)
    settings, config, rule, gate_protocol = execution_settings(protocol)
    source = m05_joint_tape.load()
    horizon = protocol['horizon']
    extra = max([protocol['settlement_sessions'], *(event.pay_lag for event in source.events)])
    dates = exchange_dates(source.origin, horizon, extra)
    assert source.history.shape == (rule['historical_sessions'], len(source.names))
    args = dates, protocol, settings, config, rule, gate_protocol
    samples, probe = [], None
    for width in protocol['block_widths']:
        choices = source.block_starts(width)
        if not len(choices):
            samples.append({'block_width': width, 'source_starts': 0, 'status': 'source_support_unavailable'})
            continue
        for seed in protocol['outer_seeds']:
            rng = np.random.default_rng(seed + width)
            paths = []
            for starts in rng.choice(choices, size=(protocol['paths_per_seed'], horizon // width)):
                scenario = draw_scenario(source, starts, width, dates[:horizon + 1 + extra])
                probe = scenario if probe is None else probe
                profiles = play_path(source, scenario, *args)
                paths.append({'starts': scenario.starts, 'profiles': profiles})
                print(width, seed, len(paths), flush=True)
            samples.append({
                'block_width': width, 'seed': seed, 'source_starts': len(choices),
                'stats': report_sample(paths, protocol, config, float(settings['initial_capital_usd'])),
                'paths': paths,
            })
    if probe is None:
        raise ValueError('annual simulation has no supported source blocks')
    causal = verify_future_execution(source, probe, *args)
    stress, gap_dates = double_gap(source, dates, horizon)
    stress_runs = play_path(source, stress, *args)
    return {
        'scope': protocol['scope'], 'origin': source.origin.isoformat(), 'end': dates[horizon].isoformat(),
        'security_ids': source.names, 'source_date_first': str(source.dates[0]), 'source_date_last': str(source.dates[-1]),
        'samples': samples, 'future_execution_perturbation': causal,
        'designed_stress': {'dates': gap_dates, 'terminal_equity_index_factor': 0.5,
                            'profiles': stress_runs},
        'inputs': list(map(file_info, (gate.replay.ENGINE.RELEASES, gate.replay.s06_scenarios.CALENDAR))),
        'code': list(map(file_info, (PROTOCOL, Path(__file__), Path(m05_joint_tape.__file__),
                                    Path(gate.__file__), Path(development.__file__), Path(risk.__file__)))),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUT / 'result.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = json.dumps(run(), indent=2, allow_nan=False) + '\n'
    if args.check:
        assert args.output.read_text() == result
        print('PASS: annual M03 policy scenario reproduced')
    else:
        args.output.write_text(result)


if __name__ == '__main__':
    main()
