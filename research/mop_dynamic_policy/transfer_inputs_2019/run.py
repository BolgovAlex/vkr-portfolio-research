"""Audit the 2019 nominal inputs and identify matching retained-position evidence."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
from typing import cast

import numpy as np
import pandas as pd

from research.mop_dynamic_policy.transfer_inputs_2021 import run as checks
from research.mop_dynamic_policy.transfer_inputs_2021.source import source_tape
from tools.data_foundation.s04_close_replay import RELEASES
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
FIRST = date(2018, 12, 31)
LAST = date(2019, 12, 31)
ROUND6 = checks.ROOT / 'research/algorithm_growth/round6'
EXTENDED = ROUND6 / 'extended_exits_2019'
PROTOCOL_SHA = '2944b0637aebc1df88b4ab9cbbcfcfb9aa200acf371a5d71f6f442ccbc06390f'
SUPPORTS = ('wide', 'basket')


def cited_evidence():
    valuation = defaultdict(list)
    terms = defaultdict(list)
    marks_files = sorted(ROUND6.glob('*/*valuation_marks.csv'))
    terms_files = sorted(ROUND6.glob('*/*terms.csv'))
    for path in marks_files:
        source = path.relative_to(checks.ROOT).as_posix()
        with path.open(encoding='utf-8', newline='') as stream:
            for row in csv.DictReader(stream):
                if not FIRST.isoformat() <= row['date'] <= LAST.isoformat():
                    continue
                if (row.get('scope') != 'valuation_only' or row.get('execution_allowed', '').lower() != 'false'
                        or not row.get('nominal_close_usd')):
                    continue
                price = Decimal(row['nominal_close_usd'])
                if not price.is_finite() or price <= 0:
                    raise ValueError(f'{source}: некорректная цена оценки')
                valuation[date.fromisoformat(row['date']), row['security_id']].append({
                    'valuation_close_usd': price, 'reference_ticker': row.get('ticker'), 'reference': source,
                })
    for path in terms_files:
        source = path.relative_to(checks.ROOT).as_posix()
        with path.open(encoding='utf-8', newline='') as stream:
            for row in csv.DictReader(stream):
                if not FIRST.isoformat() <= row['date'] <= LAST.isoformat() or not row.get('source_url'):
                    continue
                day = date.fromisoformat(row['date'])
                if row.get('amount_usd') and row.get('pay_date'):
                    cash = Decimal(row['amount_usd'])
                    payable = date.fromisoformat(row['pay_date'])
                    if cash.is_finite() and cash > 0 and payable >= day:
                        terms[day, row['security_id']].append({
                            'kind': 'cash', 'amount_usd': cash, 'payable_on': payable,
                            'reference': source, 'source_url': row['source_url'],
                        })
                if row.get('ratio'):
                    ratio = Decimal(row['ratio'])
                    if ratio.is_finite() and ratio > 0 and ratio != 1:
                        terms[day, row['security_id']].append({
                            'kind': 'split', 'ratio': ratio, 'reference': source, 'source_url': row['source_url'],
                        })
    return valuation, terms, [*marks_files, *terms_files]


def evidence_matches(gaps, events, valuation, terms):
    price_matches, action_matches = [], []
    price_gaps = gaps.get('nominal_close', ())
    event_gaps = gaps.get('corporate_terms', ())
    for day, key, reason in price_gaps:
        references = valuation.get((day, key))
        if references:
            compared = {source['valuation_close_usd'] for source in references}
            price_matches.append({'date': day, 'security_id': key, 'reason': reason,
                                  'agreed_price': len(compared) == 1, 'valuation_only_candidates': references})
    for day, key, ticker, reason, cash_failure, basis_failure in event_gaps:
        references = [row for row in terms.get((day, key), ())
                      if (row['kind'] == 'cash' and cash_failure) or (row['kind'] == 'split' and basis_failure)]
        action = events[day][key]
        action_matches.append({'date': day, 'security_id': key, 'ticker': ticker, 'reason': reason,
                               'event_type': action.event_type,
                               'raw_cash_usd': None if pd.isna(action.cash_usd) else action.cash_usd,
                               'raw_split_ratio': None if pd.isna(action.split_ratio) else action.split_ratio,
                               'cash_failure': cash_failure,
                               'basis_failure': basis_failure, 'matching_published_terms': references})
    return {
        'valuation_matches': price_matches,
        'valuation_gaps_with_one_documented_price': sum(row['agreed_price'] for row in price_matches),
        'valuation_gaps_with_only_conflicting_references': sum(not row['agreed_price'] for row in price_matches),
        'corporate_gaps': action_matches,
        'corporate_gaps_with_published_terms': sum(bool(row['matching_published_terms']) for row in action_matches),
    }


def settlement_check(signal, execution, signal_frame, clocks, releases, source):
    row = source.loc[execution]
    settlement = row.candidate_settlement_date
    proceeds = row.candidate_first_open_with_proceeds
    if (row.standard_lag != 2 or proceeds != releases[execution] or not signal < execution < settlement < proceeds
            or signal_frame.signal_at_utc.max() >= clocks[execution]
            or proceeds != min(day for day in clocks if day > settlement)):
        raise ValueError(f'{signal}: календарь исполнения, T+2 или доступность денег расходятся')
    return {'execution': execution, 'settlement_lag': 2, 'model_settlement': settlement,
            'first_open_with_proceeds': proceeds}


def execution_checks(marks, events, execution, support, trading, halts, feature_keys):
    flags = checks.coverage(marks, events, execution, support, trading, halts,
                            set(support) if feature_keys is None else feature_keys)
    if feature_keys is None:
        del flags['market_features']
    return {'keys': len(support), **flags}


def schedule_report(tape, windows, rule, features, holder_rows):
    marks, events, signals, clocks, releases, _, halts, trading, instruments, _ = tape
    listed = {item.instrument_id for item in instruments}
    source = pd.read_csv(RELEASES, usecols=['trade_date', 'standard_lag', 'candidate_settlement_date',
                                           'candidate_first_open_with_proceeds'])
    for column in ('trade_date', 'candidate_settlement_date', 'candidate_first_open_with_proceeds'):
        source[column] = pd.to_datetime(source[column]).dt.date
    source = source.set_index('trade_date', verify_integrity=True)
    report, schedule = {}, []
    prior = {label: set() for label in SUPPORTS}
    for signal, frame in sorted(signals.items()):
        planned, = frame.next_scheduled_session.unique()
        execution = pd.Timestamp(planned).date()
        dates = settlement_check(signal, execution, frame, clocks, releases, source)
        names, history = windows[signal]
        if (history.shape != (rule['historical_sessions'], len(names)) or not np.isfinite(history).all()
                or (history <= 0).any() or len(names) != len(set(names)) or set(names) - listed):
            raise ValueError(f'{signal}: неверная история или ключи выпущенной поддержки S02')
        eligible = frame.loc[frame.security_id.isin(names) & np.isfinite(frame.volatility_63_annualized)
                             & frame.volatility_63_annualized.gt(0)]
        selected = tuple(eligible.sort_values(['volatility_63_annualized', 'security_id']).security_id.head(16))
        if len(set(selected)) != 16 or any(not key.startswith('CUSIP.') for key in selected):
            raise ValueError(f'{signal}: контрольная корзина должна иметь 16 уникальных ключей CUSIP')
        training = checks.support_for(holder_rows, signal)
        if training['mature_dates'] != 60 or training['latest_outcome'] >= signal:
            raise ValueError(f'{signal}: недостаточно зрелых дат обучения')
        supports = {'wide': names, 'basket': selected}
        report[str(signal)] = row = dates | {'history_sessions': history.shape[0], 'holder_training': training}
        for label, ids in supports.items():
            row[label] = execution_checks(marks, events, execution, ids, trading, halts, features.get(signal, set()))
            former = sorted(prior[label] - set(ids))
            row[label]['potential_off_roster_sales'] = execution_checks(
                marks, events, execution, former, trading, halts, None)
            prior[label].update(ids)
        row['basket']['ids'] = selected
        schedule.append((execution, supports))
    if any(right[0] <= left[0] for left, right in zip(schedule, schedule[1:])):
        raise ValueError('Даты исполнения не возрастают')
    return report, schedule


def potential_holds(tape, days, schedule, valuation, terms):
    cycle = {label: defaultdict(set) for label in SUPPORTS}
    retained = {label: defaultdict(set) for label in SUPPORTS}
    for index, (execution, supports) in enumerate(schedule):
        interval_end = schedule[index + 1][0] if index + 1 < len(schedule) else LAST
        for day in days:
            if day < execution:
                continue
            for label, names in supports.items():
                retained[label][day].update(names)
                if day <= interval_end:
                    cycle[label][day].update(names)
    marks, events = tape[:2]
    extended_path = (EXTENDED / 'valuation_marks.csv').relative_to(checks.ROOT).as_posix()
    extended_keys = {key for key, references in valuation.items()
                     if any(row['reference'] == extended_path for row in references)}
    result = {}
    for name, groups in (('between_executions', cycle), ('retention_to_year_end', retained)):
        result[name] = by_support = {}
        for label, active in groups.items():
            audit = checks.mark_checks(marks, events, days, active)
            gaps = cast(dict, audit['gaps'])
            references = evidence_matches(gaps, events, valuation, terms)
            close_gaps = gaps.get('nominal_close', ())
            stats = dict(Counter(row[2] for row in close_gaps))
            overlap = {(day, key) for day, key in extended_keys if key in active.get(day, ())}
            missing = {(day, key) for day, key, _ in close_gaps}
            by_support[label] = audit | {
                'close_gap_reasons': stats, 'matching_evidence': references,
                'extended_exits_2019': {'reference_keys_in_calendar': len(extended_keys),
                                        'overlap_with_possible_positions': len(overlap),
                                        'overlap_with_missing_marks': len(overlap & missing)},
            }
    return result


def calculate():
    protocol = file_info(HERE / 'PROTOCOL.md')
    if protocol['sha256'] != PROTOCOL_SHA:
        raise ValueError('Изменен зафиксированный до расчета протокол')
    rule = load_json(checks.RULE)
    tape, windows = source_tape(FIRST, LAST, rule)
    marks, _, signals, clocks, *_ = tape
    input_paths = cast(tuple[Path, ...], tape[-1])
    days = sorted(clocks)
    if not marks.index.is_unique or len(days) != 253 or (days[0], days[-1]) != (FIRST, LAST):
        raise ValueError('Ожидался уникальный календарь из 253 оценочных дат')
    if len(signals) != 12 or set(signals) != set(windows):
        raise ValueError('Ожидались 12 общих сигналов S02 и S04')
    features, holder_rows = checks.read_datapoints()
    report, schedule = schedule_report(tape, windows, rule, features, holder_rows)
    valuation, terms, references = cited_evidence()
    holds = potential_holds(tape, days, schedule, valuation, terms)
    released = checks.common.gate.released
    files = (Path(__file__), Path(checks.__file__), HERE.parent / 'transfer_inputs_2021/source.py', checks.RULE,
             checks.FEATURES, checks.HOLDERS, released.ADMISSIONS, released.BARS, released.WINDOWS,
             released.MANIFEST, RELEASES, *input_paths)
    return {
        'environment': {'python': python_version(), **{name: version(name) for name in ('numpy', 'pandas', 'pyarrow')}},
        'first_close': FIRST, 'last_close': LAST, 'calendar_marks': len(days), 'scheduled_decisions': len(report),
        'raw_tape_inputs': [protocol, *map(file_info, dict.fromkeys(files))],
        'readiness_reference_files': [*map(file_info, (*references, EXTENDED / 'result.json'))],
        'signals': report, **holds,
        'limitations': ['conditional_development_inputs', 'conditional_proceeds_calendar',
                        'session_volume_is_not_auction_capacity', 'nominal_reference_candidates_not_applied',
                        'shared_monthly_ranks_and_cash_replay_pending'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    result = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n'
    if not check:
        print(result, end='')
    elif result != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Аудит входов 2019 разошелся с квитанцией\n')
    else:
        print('Аудит входов 2019 совпал')


if __name__ == '__main__':
    main()
