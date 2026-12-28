"""Versioned research harness for the joint 2020 conditional Close ledger."""

from argparse import ArgumentParser
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path
import platform
from unittest.mock import patch

import pandas as pd
import pyarrow

from tools.data_foundation import s04_close_replay as engine
from tools.data_foundation import s04_joint_2020_r5_verify as verifier
from tools.data_foundation import s04_r4_aph as aph
from tools.data_foundation import s04_r4_fund_controls as funds
from tools.data_foundation import s04_replay_r4 as stock
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s04/joint_2020_r5'
PROTOCOL = OUT / 'protocol.json'
D = engine.D
MARK = 'nominal_close_candidate_usd'


@dataclass(frozen=True)
class Case:
    stock_rule: str | None
    fund: str

    @property
    def name(self):
        return f'{self.stock_rule or "standalone"}__{self.fund}'


def ordered_targets(signal, case, plan):
    targets = {}
    fund_ids = set(funds.FUNDS.values())
    if case.stock_rule:
        count = plan['stock_controls'][case.stock_rule]
        sort = ['security_id']
        if case.stock_rule.endswith('low_volatility'):
            sort.insert(0, 'volatility_63_annualized')
        stock_signal = signal.loc[~signal.security_id.isin(fund_ids)]
        assert len(stock_signal) >= count
        targets.update(dict.fromkeys(stock_signal.sort_values(sort).head(count).security_id,
                                    D(plan['stock_target']) / count))
    if case.fund != 'cash':
        targets[funds.FUNDS[case.fund]] = D(plan['fund_target'])
    return targets


def joint_order_batch(snapshot, signal, nav, available, case, plan, fee_rate, *, round_limits):
    assert round_limits
    targets = ordered_targets(signal, case, plan)
    signal_prices = signal.set_index('security_id', verify_integrity=True).close_nominal_candidate_usd.to_dict()
    held = {key: units for key, units in snapshot.positions.items() if units}
    sales, buys = [], []
    band = D(plan['limit_band'])
    for key in sorted(targets.keys() | held.keys()):
        reference = D(str(signal_prices[key])) if key in signal_prices else snapshot.marks[key].value
        target = int(nav * targets[key] / reference) if key in targets else 0
        delta = D(target) - held.get(key, D(0))
        if delta < 0:
            sales.append((key, delta, (reference * (1 - band)).quantize(D('.01'), rounding=ROUND_CEILING)))
        elif delta > 0:
            buys.append((key, delta, (reference * (1 + band)).quantize(D('.01'), rounding=ROUND_FLOOR)))
    reserved = sum(qty * limit * (1 + fee_rate) for _, qty, limit in buys)
    scale = min(D(1), available / reserved) if reserved else D(1)
    scaled = [(key, D(int(qty * scale)), limit) for key, qty, limit in buys]
    return [*sales, *(row for row in scaled if row[1])]


def select_days(mapping, start, end):
    return {day: value for day, value in mapping.items() if start <= day <= end}


def study_inputs(plan):
    baseline = load_json(stock.BASELINE)
    marks, actions, signals, clocks, releases, tape, halts, trade_keys, universe, files = stock.inputs_r3(baseline)
    stock.aon.apply_aon(marks, actions, clocks, signals)
    aph.apply_aph(marks, actions)
    start, end = date.fromisoformat(plan['first_session']), date.fromisoformat(plan['last_session'])
    last_signal = date.fromisoformat(plan['last_signal'])
    calendar = pd.read_csv(funds.CALENDAR, parse_dates=['date'],
                           usecols=['date', 'close_at_utc', 'is_month_end', 'signal_at_utc']).set_index('date')
    calendar = calendar.loc[str(start):str(end)].copy()
    for col in ('close_at_utc', 'signal_at_utc'):
        calendar[col] = pd.to_datetime(calendar[col], utc=True, format='mixed')
    common_clocks = select_days(clocks, start, end)
    assert common_clocks == dict(zip(calendar.index.date, calendar.close_at_utc, strict=True))
    stock_signals = select_days(signals, start, last_signal)
    assert len(stock_signals) == 12
    quotes = pd.read_csv(funds.QUOTES, parse_dates=['date'])
    terms = pd.read_csv(funds.TERMS, parse_dates=['ex_date', 'record_date', 'pay_date'])
    terms = terms.loc[terms.ex_date.between(pd.Timestamp(start), pd.Timestamp(end))]
    fund_data = {symbol: funds.fund_inputs(symbol, quotes, terms, calendar, releases) for symbol in funds.FUNDS}
    stock_marks = marks.loc[pd.IndexSlice[pd.Timestamp(start):pd.Timestamp(end), :], :]
    stock_actions = select_days(actions, start, end)
    daily_trade = {(day, key) for day, key in trade_keys if start <= day <= end}
    held_halts = {(day, key) for day, key in halts if start <= day <= end}
    stock_only = (stock_marks, stock_actions, stock_signals, common_clocks, releases, tape,
                  held_halts, daily_trade, universe, files)
    return stock_only, fund_data, quotes


def case_inputs(case, stock_only, fund_data):
    if case.fund == 'cash' and case.stock_rule:
        return stock_only
    if case.fund == 'cash':
        marks, _, signals, clocks, releases, _, _, _, _, files = stock_only
        empty = marks.iloc[:0].copy()
        empty.index = empty.index.remove_unused_levels()
        return empty, {}, signals, clocks, releases, {}, set(), set(), [], files
    fund_only = fund_data[case.fund]
    if not case.stock_rule:
        return fund_only
    marks, actions, signals, clocks, releases, tape, halts, trade_keys, universe, files = stock_only
    fund_marks, fund_actions, fund_signals, _, _, _, _, fund_trade, fund_universe, _ = fund_only
    assert marks.index.intersection(fund_marks.index).empty and set(signals) == set(fund_signals)
    actions = {day: {**actions.get(day, {}), **fund_actions.get(day, {})} for day in actions.keys() | fund_actions.keys()}
    signals = {day: pd.concat([frame, fund_signals[day]], ignore_index=True) for day, frame in signals.items()}
    marks = pd.concat([marks, fund_marks]).sort_index()
    return marks, actions, signals, clocks, releases, tape, halts, trade_keys | fund_trade, universe + fund_universe, files


def run(case, plan, inputs, pinned_orders, mutation=None):
    settings = dict(start=date.fromisoformat(plan['first_session']), bps=plan['commission_bps_per_side'])
    # The immutable r4 entry point has no decision callback. Replace only its order
    # policy within this sequential harness, then restore it before the control replay.
    with patch.object(engine, 'order_batch', joint_order_batch):
        trace = engine.replay(plan, inputs, policy=case, mutation=mutation, **settings)
    trace[0]['policy'] = case.name
    if pinned_orders:
        if case.stock_rule:
            name, weight, count = case.stock_rule, plan['stock_target'], plan['stock_controls'][case.stock_rule]
        else:
            name, weight, count = 'fund_only', plan['fund_target'], 1
        settings['policy'] = name
        legacy_plan = {**plan, 'controls': {name: count}, 'risky_weight': weight}
        legacy = engine.replay(legacy_plan, inputs, **settings)
        assert trace[1:] == legacy[1:]
        assert {k: v for k, v in trace[0].items() if k != 'policy'} == {
            k: v for k, v in legacy[0].items() if k != 'policy'}
    return trace, verifier.reconcile(case, plan, inputs, trace, funds.FUNDS, mutation=mutation)


def stage_receipts(stock_files):
    split_source = stock.r2.paths
    receipts = [*stock_files, PROTOCOL, stock.BASELINE, stock.PROTOCOL, stock.OUT / 'replay.json',
                stock.aon.SOURCE, aph.OVERLAY, *[getattr(stock.r2, label) for label in ('MARKS', 'EVENTS', 'EXECUTIONS', 'SPLITS')],
                *[getattr(stock.r3, label) for label in ('BASE_CASH', 'FULL_CASH', 'NEW_MARKS')],
                split_source.PROTOCOL, split_source.BARS, split_source.EVENTS, split_source.DISTRIBUTIONS,
                split_source.IDENTITIES, split_source.TERMS,
                funds.QUOTES, funds.TERMS, funds.CALENDAR, funds.OUT / 'manifest.json', funds.OUT / 'control_replay_2020.json']
    code = [Path(module.__file__) for module in (engine, engine.ledger, verifier, stock, stock.r2,
                                                stock.r3, stock.aon, split_source, aph, funds)]
    return ([file_info(path) for path in dict.fromkeys(receipts)], [file_info(path) for path in [Path(__file__), *code]])


def main():
    parser = ArgumentParser()
    parser.add_argument('--check', action='store_true', help='Reproduce and compare with preserved r5 ledgers')
    args = parser.parse_args()
    started = datetime.now(timezone.utc).isoformat()
    plan = load_json(PROTOCOL)
    assert plan['development_end'] == '2021-12-31' and plan['last_session'] <= plan['development_end']
    assert plan['cash_interest_rate'] == '0'
    stock_only, fund_data, quotes = study_inputs(plan)
    conflict = quotes.loc[quotes.quote_status.eq('conditional_mark_conflict')]
    assert len(conflict) == 1 and conflict.iloc[0].symbol == 'IEF'
    conflict = conflict.iloc[0]
    cash_and_funds = [Case(None, fund) for fund in plan['standalone_controls']]
    joint = [Case(rule, fund) for rule in plan['stock_controls'] for fund in plan['fund_controls']]
    result, daily, orders, fills = {}, [], [], []
    with localcontext() as context:
        context.prec = 40
        for case in [*cash_and_funds, *joint]:
            inputs = case_inputs(case, stock_only, fund_data)
            pinned = bool(case.stock_rule) != (case.fund != 'cash')
            trace, (stats, rows) = run(case, plan, inputs, pinned)
            result[case.name] = {'ledger': trace[0], 'reconciliation': stats, 'matches_pinned_entry_point': pinned}
            daily.extend({'case': case.name, **row} for row in rows)
            orders.extend((case.name, day, key, qty, limit) for day, _, batch in trace[1] for key, qty, limit in batch)
            fills.extend((case.name, *row) for row in trace[2])
            print(case.name, trace[0]['last_completed_session'], stats['terminal_nav_usd'], flush=True)
            if case.fund == 'IEF':
                marks = inputs[0].copy()
                marks.at[(conflict.date, conflict.security_id), MARK] = conflict.yahoo_close_usd
                alternate, (alternative_stats, _) = run(case, plan, (marks, *inputs[1:]), False)
                assert alternate[1:3] == trace[1:3]
                changed = [[str(before[0]), str(after[1] - before[1])]
                           for before, after in zip(trace[3], alternate[3], strict=True) if before != after]
                assert all(day == str(conflict.date.date()) for day, _ in changed)
                result[case.name]['ief_close_sensitivity'] = {
                    'changed_nav': changed, 'orders_and_fills_unchanged': True,
                    'alternate_maximum_drawdown': alternative_stats['maximum_drawdown'],
                    'terminal_nav_unchanged': alternate[3][-1] == trace[3][-1]}
                assert alternate[3][-1] == trace[3][-1]
            if case.stock_rule and case.fund != 'cash':
                key = funds.FUNDS[case.fund]
                first_fund_fill = next(row for row in trace[2] if row[1] == key)
                first_signal = trace[1][0][0]
                assert first_fund_fill[0] == inputs[2][first_signal].next_scheduled_session.iloc[0].date()
                changed, _ = run(case, plan, inputs, False, mutation=(first_fund_fill[0], key))
                assert changed[1][0] == trace[1][0] and first_fund_fill not in changed[2]
                result[case.name]['first_fund_quote_mutation'] = {
                    'execution_date': str(first_fund_fill[0]), 'first_decision_unchanged': True, 'original_fill_removed': True,
                    'affected_input': key, 'price_multiplier': '1.20'}
    for rule in plan['stock_controls']:
        members = [result[Case(rule, fund).name]['ledger'] for fund in plan['fund_controls']]
        common = min(row['daily_marks'] for row in members)
        for fund in plan['fund_controls']:
            case = Case(rule, fund)
            case_daily = [row for row in daily if row['case'] == case.name]
            assert len(case_daily) >= common
            result[case.name]['paired_end_session'] = str(case_daily[common - 1]['date'])
            result[case.name]['paired_nav_usd'] = str(case_daily[common - 1]['nav_usd'])
    files = {
        'daily.csv': pd.DataFrame(daily),
        'orders.csv': pd.DataFrame(orders, columns=['case', 'signal_date', 'security_id', 'quantity', 'limit_usd']),
        'fills.csv': pd.DataFrame(fills, columns=['case', 'date', 'security_id', 'quantity', 'price_usd', 'fee_usd']),
    }
    for name, frame in files.items():
        target = OUT / name
        if args.check:
            assert target.read_text(encoding='utf-8') == frame.to_csv(index=False, lineterminator='\n'), name
        else:
            frame.to_csv(target, index=False, lineterminator='\n')
    inputs_hashes, code_hashes = stage_receipts(stock_only[-1])
    report = {'run_id': plan['id'], 'stage': 'development', 'protocol_id': plan['id'],
              'reason_for_run': plan['reason_for_run'], 'configuration': plan, 'seed': None,
              'data_period': [plan['first_session'], plan['last_session']], 'fit_label_cutoff': None,
              'inputs': inputs_hashes, 'code': code_hashes, 'outputs': [file_info(OUT / name) for name in files],
              'environment': {'python': platform.python_version(), 'pandas': pd.__version__, 'pyarrow': pyarrow.__version__},
              'full_cases': sum(row['ledger']['unknown'] is None and row['ledger']['daily_marks'] == 254 for row in result.values()),
              'strict_execution_certified': False, 'reserved_outcomes_read': False,
              'run_results': result}
    if args.check:
        prior = load_json(OUT / 'result.json')
        assert report == {key: value for key, value in prior.items() if key not in {'started_at', 'ended_at'}}
        print('Verified preserved CSV files, receipts, and historical replay', flush=True)
    else:
        save_json(OUT / 'result.json', {**report, 'started_at': started, 'ended_at': datetime.now(timezone.utc).isoformat()})


if __name__ == '__main__':
    main()
