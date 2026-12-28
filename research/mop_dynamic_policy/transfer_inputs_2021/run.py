"""Check 2021 prices, actions, trading support and mature ML inputs before replay."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version

import numpy as np
import pandas as pd

from research.mop_dynamic_policy.ledger_smoke.run import replay_targets
from research.mop_dynamic_policy.transfer_inputs_2021.gaps import restore
from research.mop_dynamic_policy.transfer_inputs_2021.source import (
    MARK, ROOT, source_rights, source_tape,
)
from tools.s09 import m03_long_common as common
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
FIRST = date(2020, 12, 31)
LAST = date(2021, 12, 31)
RULE = ROOT / 'research/stages/s06/scenarios/protocol.json'
LEDGER_RULE = ROOT / 'research/stages/s04/joint_2020_r5/protocol.json'
DAILY_PANEL = ROOT / 'data/release_v1/prices/daily_panel.parquet'
FEATURES = ROOT / 'research/stages/s03/feature_release/development_features.parquet'
HOLDERS = ROOT / 'research/data_foundation/s04/development_holder_labels.parquet'
MARKET_FEATURES = ['momentum_21', 'volatility_21_annualized', 'relative_volume_20', 'atr_14_pct']


def read_datapoints():
    features = pd.read_parquet(FEATURES, columns=['signal_date', 'security_id', *MARKET_FEATURES])
    holder = pd.read_parquet(HOLDERS, columns=[
        'signal_date', 'security_id', 'end', 'outcome_status', 'gross_holder_return_before_costs',
        'historical_first_version_confirmed',
    ])
    for table in (features, holder):
        table['signal_date'] = pd.to_datetime(table.signal_date).dt.date
        if table.duplicated(['signal_date', 'security_id']).any():
            raise ValueError('Повтор ключа дата и выпуск в источнике ML')
    features = features.loc[np.isfinite(features[MARKET_FEATURES]).all(axis=1)
                            & features.volatility_21_annualized.gt(0), ['signal_date', 'security_id']]
    feature_on_day = features.groupby('signal_date').security_id.agg(set).to_dict()
    complete = holder.loc[holder.outcome_status.eq('complete_conditional_holder_path')
                          & np.isfinite(holder.gross_holder_return_before_costs)].copy()
    complete['end'] = pd.to_datetime(complete.end).dt.date
    if complete.end.isna().any() or (complete.end <= complete.signal_date).any():
        raise ValueError('Нарушена последовательность сигнала и окончания метки')
    labeled = features.merge(complete, on=['signal_date', 'security_id'], validate='one_to_one')
    return feature_on_day, labeled


def support_for(rows, signal):
    mature = rows.loc[rows.end < signal]
    cohorts = sorted(set(mature.signal_date))[-60:]
    training = mature.loc[mature.signal_date.isin(cohorts)]
    return {
        'mature_dates': len(cohorts), 'training_rows': len(training),
        'latest_outcome': max(training.end),
        'confirmed_first_version_rows': int(training.historical_first_version_confirmed.sum()),
    }


def coverage(marks, events, day, ids, trading, halts, feature_keys):
    quotes = marks.xs(pd.Timestamp(day), level='date')[MARK].reindex(ids)
    has_quote = set(quotes.index[np.isfinite(quotes) & quotes.gt(0)])
    open_for_trade = {key for key in ids if (day, key) in trading}
    observed_halt = {key for key in ids if (day, key) in halts}
    has_conflict = {key for key, action in events.get(day, {}).items()
                    if action.basis_failure or action.cash_failure or action.split_ratio != 1}
    sets = {
        'positive_nominal_close': has_quote,
        'independent_positive_session_volume': open_for_trade,
        'without_known_halt': set(ids) - observed_halt,
        'without_event_conflict': set(ids) - has_conflict,
        'market_features': set(ids) & feature_keys,
    }
    return {name: len(valid) for name, valid in sets.items()} | {
        'all_conditions': len(set.intersection(*sets.values())),
        'gaps': {name: sorted(set(ids) - valid) for name, valid in sets.items() if set(ids) - valid},
    }


def mark_checks(marks, events, days, active):
    counts, gaps = Counter(), defaultdict(list)
    for day in days:
        frame = marks.xs(pd.Timestamp(day), level='date')
        for key in sorted(active[day]):
            counts['positions_possible'] += 1
            if key in frame.index and np.isfinite(frame.at[key, MARK]) and frame.at[key, MARK] > 0:
                counts['positive_mark'] += 1
                counts['mark_only'] += int(frame.at[key, 'quote_status'] == 'supplemental_nominal_valuation_only')
            else:
                reason = frame.at[key, 'quote_status'] if key in frame.index else 'missing_key'
                gaps['nominal_close'].append([day, key, reason])
            action = events.get(day, {}).get(key)
            if action is None:
                continue
            counts['with_event'] += 1
            if action.cash_failure or action.basis_failure:
                gaps['corporate_terms'].append([day, key, action.source_symbol, action.event_status,
                                                bool(action.cash_failure), bool(action.basis_failure)])
    return {key: counts[key] for key in ('positions_possible', 'positive_mark', 'mark_only', 'with_event')} | {
        'gaps': dict(gaps),
    }


def check_terminal_receivables(base, base_rights, tape, rights, receipts):
    start = date(2021, 11, 30)
    keys = ('CUSIP.713448108', 'CUSIP.69351T106', 'CUSIP.931142103', 'CUSIP.609207105')
    settings = {**load_json(LEDGER_RULE), 'first_session': str(start), 'limit_band': '0.04'}

    def targets(*_):
        return dict.fromkeys(keys, Decimal('0.1'))

    def run(inputs, rights_tape):
        cut, plan = common.gate.through(inputs, settings, LAST)
        marks, events, signals, clocks, *rest = cut
        sliced = (marks, events, {start: signals[start]},
                  {day: stamp for day, stamp in clocks.items() if day >= start}, *rest)
        with rights_tape.adapt():
            return replay_targets(sliced, plan, targets, name='terminal_cash_control')

    prior, _, _, _ = run(base, base_rights)
    trace, accounting, daily, _ = run(tape, rights)
    if trace[2] != prior[2] or {fill[1] for fill in trace[2]} != set(keys):
        raise ValueError('Техническая контрольная корзина требует те же четыре заполненные покупки')
    amounts = {row['security_id']: Decimal(row['amount_usd']) for row in receipts}
    expected = sum(quantity * amounts[key] for _, key, quantity, _, _ in trace[2])
    initial_cash = daily[0]['settled_cash_usd']
    cash_after_buys = initial_cash - sum(quantity * price + fee for _, _, quantity, price, fee in trace[2])
    if (prior[0]['unknown']['reason'] != 'payment_outside_development'
            or trace[0]['unknown'] is not None or daily[-1]['date'] != LAST
            or Decimal(accounting['maximum_nav_error_usd']) != 0
            or daily[-1]['receivable_count'] != len(keys) or daily[-1]['dividend_receivables_usd'] != expected
            or daily[-1]['settled_cash_usd'] != cash_after_buys or accounting['released_dividend_claims'] != 0):
        raise ValueError(f'Не сошелся терминальный контроль прав: {prior[0]}')
    return {'base_stop': prior[0]['unknown'], 'quantities': {key: int(qty) for _, key, qty, _, _ in trace[2]},
            'expected_ending_receivables_usd': expected, 'ending_cash_usd': cash_after_buys,
            'accounting': accounting}


def calculate():
    rule = load_json(RULE)
    raw, scenario_support = source_tape(FIRST, LAST, rule)
    base, base_rights, overlays = source_rights(raw)
    tape, rights, restored = restore(base, base_rights, end=LAST)
    marks, events, signals, clocks, releases, _, halts, trading, universe, input_paths = tape
    days = sorted(clocks)
    if not marks.index.is_unique or len(days) != 253 or days[0] != FIRST or days[-1] != LAST:
        raise ValueError('Ожидался уникальный календарь из 253 оценочных дат')
    if len(signals) != 12 or set(scenario_support) != set(signals):
        raise ValueError('Ожидались 12 сигналов с общей поддержкой S02 и S04')
    if trading & rights.valuation_only or trading - base[7]:
        raise ValueError('Цена только для оценки попала в допуск торгов')
    feature_lookup, holder_rows = read_datapoints()
    active_interval = defaultdict(set)
    active_retained = defaultdict(set)
    report = {}
    schedule = []
    registered = {item.instrument_id for item in universe}
    for signal, frame in sorted(signals.items()):
        scheduled, = frame.next_scheduled_session.unique()
        execution = pd.Timestamp(scheduled).date()
        if frame.signal_at_utc.max() >= clocks[execution] or not execution < releases[execution]:
            raise ValueError(f'Неверная очередность для {signal}')
        names, history = scenario_support[signal]
        valid = np.isfinite(history).all(axis=0) & (history > 0).all(axis=0)
        if not all(valid) or set(names) - registered:
            raise ValueError(f'Не прошли проверки цены и идентификаторов {signal}')
        selected = tuple(frame.loc[frame.security_id.isin(names)]
                         .dropna(subset=['volatility_63_annualized'])
                         .sort_values(['volatility_63_annualized', 'security_id']).security_id.head(16))
        if len(set(selected)) != 16:
            raise ValueError(f'Меньше 16 допущенных имен {signal}')
        schedule.append((execution, selected))
        flags = coverage(marks, events, execution, names, trading, halts, feature_lookup[signal])
        basket_flags = coverage(marks, events, execution, selected, trading, halts, feature_lookup[signal])
        report[str(signal)] = {
            'execution': execution, 'model_settlement': releases[execution],
            'eligible_ids': len(names), 'history_sessions': int(history.shape[0]),
            'coverage': flags,
            'basket': {'ids': selected, **basket_flags},
            'holder_training': support_for(holder_rows, signal),
        }

    for index, (execution, selected) in enumerate(schedule):
        end = schedule[index + 1][0] if index + 1 < len(schedule) else LAST
        for day in days:
            if execution <= day <= end:
                active_interval[day].update(selected)
            if execution <= day:
                active_retained[day].update(selected)
    active_children = defaultdict(set)
    for (effective, parent), right in rights.spin_offs.items():
        if parent in active_retained[effective]:
            for day in days:
                if day >= effective:
                    active_children[day].add(right.child)
    released = common.gate.released
    files = [Path(__file__), HERE / 'source.py', HERE / 'gaps.py', HERE / 'PROTOCOL.md',
             RULE, LEDGER_RULE, DAILY_PANEL, FEATURES, HOLDERS,
             released.ADMISSIONS, released.BARS, released.WINDOWS, released.MANIFEST, *input_paths]
    return {
        'environment': {'python': python_version(), **{name: version(name) for name in ('numpy', 'pandas', 'pyarrow')}},
        'first_close': FIRST, 'last_close': LAST, 'calendar_marks': len(days),
        'input_files': [file_info(path) for path in dict.fromkeys(files)],
        'documented_overlays': overlays,
        'restored': restored,
        'normal_model_trade_keys_removed': sorted(base[7] - trading),
        'signals': report,
        'base_cycle_marks': mark_checks(*base[:2], days, active_interval),
        'base_retention_marks': mark_checks(*base[:2], days, active_retained),
        'cycle_marks': mark_checks(marks, events, days, active_interval),
        'retention_marks': mark_checks(marks, events, days, active_retained),
        'potential_child_marks': mark_checks(marks, events, days, active_children),
        'terminal_cash_control': check_terminal_receivables(base, base_rights, tape, rights, restored['terminal_cash']),
        'limitations': ['conditional_development_inputs', 'modeled_settlement', 'spin_off_ledger_acceptance_pending',
                        'session_volume_is_not_auction_capacity_or_actual_fill', 'shared_monthly_ranks_pending'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(), indent=2, ensure_ascii=False, default=str) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Проверка данных 2021 расходится с result.json\n')
        print('Проверка данных 2021 пройдена')
    else:
        print(content, end='')


if __name__ == '__main__':
    main()
