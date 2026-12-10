"""Apply the accepted 2019 evidence to an explicit valuation and cash overlay."""

import argparse
from collections import Counter
import csv
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.mop_dynamic_policy.transfer_inputs_2019 import run as readiness
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
BASELINE = readiness.HERE / 'result.json'
BASELINE_SHA = '8a79d3056e8fdbc64796070ecaae789ec52c8169cd3e16a0848cb2d660ff6d9a'
PROTOCOL_SHA = '5cb4819c9f2586c6b846bf29113a676a93d2594517a35ce183bb650568cf0d84'
ROOT = readiness.checks.ROOT
MARK = readiness.checks.MARK
VALUATION_ONLY = 'supplemental_nominal_valuation_only'
MOVES = readiness.ROUND6 / 'identity_bridge/moves.csv'
PATHS = ROOT / 'research/data_foundation/s04/development_daily_paths.parquet'
VFC = readiness.ROUND6 / 'vfc_holder_distribution/result.json'
HORIZONS = ('between_executions', 'retention_to_year_end')


def lock(path, expected):
    record = file_info(path)
    if record['sha256'] != expected:
        raise ValueError(f'Изменился зафиксированный вход {path.name}')
    return record


def source_rows(evidence, lock_index):
    referenced = {row['reference'] for item in evidence['valuation_matches']
                  for row in item['valuation_only_candidates']}
    referenced.update(row['reference'] for item in evidence['corporate_gaps']
                      for row in item['matching_published_terms'])
    rows, receipts = {}, []
    for ref in sorted(referenced):
        path = ROOT / ref
        receipts.append(lock(path, lock_index[ref]))
        with path.open(encoding='utf-8', newline='') as stream:
            rows[ref] = {(row['date'], row['security_id']): row for row in csv.DictReader(stream)}
    return rows, receipts


def positive(value):
    return bool(pd.notna(value) and np.isfinite(value) and value > 0)


def apply_marks(marks, trading, candidates, sources):
    covered, results, rejected = {}, [], []
    for candidate in candidates:
        day, key = candidate['date'], candidate['security_id']
        refs = candidate['valuation_only_candidates']
        location = pd.Timestamp(day), key
        trade_key = date.fromisoformat(day), key
        if trade_key in trading or (location in marks.index and positive(marks.at[location, MARK])):
            rejected.append([day, key, 'existing_trade_key' if trade_key in trading else 'positive_native_mark'])
            continue
        values = set()
        for ref in refs:
            proof = sources[ref['reference']][day, key]
            value = Decimal(proof['nominal_close_usd'])
            if (proof['scope'] != 'valuation_only' or proof['execution_allowed'].lower() != 'false'
                    or not value.is_finite() or value <= 0 or value != Decimal(ref['valuation_close_usd'])):
                raise ValueError(f'{day}/{key}: исходная квитанция цены расходится')
            values.add(value)
        if not candidate['agreed_price'] or len(values) != 1:
            rejected.append([day, key, 'conflicting_valuation_references'])
            continue
        value, = values
        covered[location] = float(value)
        results.append([day, key, str(value), sorted(ref['reference'] for ref in refs)])
    additions = pd.MultiIndex.from_tuples(covered, names=marks.index.names)
    amended = marks.reindex(marks.index.union(additions)).copy()
    amended.loc[additions, MARK] = list(covered.values())
    amended.loc[additions, 'quote_status'] = VALUATION_ONLY
    preserved = marks.index.difference(additions)
    pd.testing.assert_frame_equal(marks.loc[preserved], amended.loc[preserved], check_dtype=False)
    native_positive = marks.index[marks[MARK].map(positive)]
    pd.testing.assert_frame_equal(marks.loc[native_positive], amended.loc[native_positive], check_dtype=False)
    return amended, results, rejected


def apply_cash(events, candidates, sources):
    amended = {day: dict(rows) for day, rows in events.items()}
    applied, deferred = [], []
    for candidate in candidates:
        day, key = candidate['date'], candidate['security_id']
        old = events[date.fromisoformat(day)][key]
        matches = candidate['matching_published_terms']
        if not matches:
            continue
        accepted = []
        for match in matches:
            if match['kind'] != 'cash':
                continue
            proof = sources[match['reference']][day, key]
            rate, payable = Decimal(proof['amount_usd']), proof['pay_date']
            if (rate != Decimal(match['amount_usd']) or payable != match['payable_on']
                    or proof['source_url'] != match['source_url']):
                raise ValueError(f'{day}/{key}: условия выплаты расходятся с квитанцией')
            if (old.cash_failure and not old.basis_failure and old.split_ratio == 1 and old.event_type == 'dividends'
                    and proof['symbol'] == old.source_symbol and (proof.get('legal_security_id') or key) == key
                    and proof.get('evidence_grade', '').startswith('issuer') and rate.is_finite() and rate > 0
                    and day <= proof.get('record_date', '') < payable
                    and (pd.isna(old.cash_usd) or old.cash_usd == 0 or Decimal(str(old.cash_usd)) == rate)
                    and (pd.isna(old.payable_on) or pd.Timestamp(old.payable_on).date().isoformat() == payable)):
                accepted.append((rate, payable, proof, match))
        if len({(rate, payable) for rate, payable, _, _ in accepted}) != 1:
            deferred.append(candidate)
            continue
        rate, payable, proof, match = accepted[0]
        amended[date.fromisoformat(day)][key] = old._replace(
            cash_failure=False, cash_usd=float(rate), payable_on=pd.Timestamp(payable),
            event_evidence=proof['source_url'], cash_source_grade=proof['evidence_grade'],
            event_status='confirmed_2019_issuer_cash_terms',
        )
        applied.append({'date': day, 'security_id': key, 'ticker': old.source_symbol,
                        'record_date': proof['record_date'], 'amount_usd': rate, 'payable_on': payable,
                        'reference': match['reference'], 'source_url': proof['source_url']})
    changes = {(str(day), key) for day, rows in events.items() for key, action in rows.items()
               if amended[day][key] is not action}
    if changes != {(item['date'], item['security_id']) for item in applied}:
        raise ValueError('Изменились события вне заявленных денежных дополнений')
    confirmed = [(day, key) for day, rows in events.items() for key, action in rows.items()
                 if not action.cash_failure and positive(action.cash_usd) and pd.notna(action.payable_on)]
    if any(amended[day][key] is not events[day][key] for day, key in confirmed):
        raise ValueError('Изменилось подтвержденное ранее денежное событие')
    return amended, applied, deferred, len(confirmed)


def probe_residual(gaps, marks, cta):
    with MOVES.open(encoding='utf-8', newline='') as stream:
        bridges = {row['old_id']: row for row in csv.DictReader(stream)}
    local = pd.read_parquet(PATHS, columns=['date', 'security_id', MARK, 'basis_failure'],
                            filters=[('security_id', 'in', sorted({row[1] for row in gaps})),
                                     ('date', '>=', pd.Timestamp(readiness.FIRST)),
                                     ('date', '<=', pd.Timestamp(readiness.LAST))])
    positive_paths = {(row.date.date().isoformat(), row.security_id)
                      for row in local.itertuples(index=False)
                      if positive(getattr(row, MARK)) and not row.basis_failure}
    for day, key, reason in gaps:
        day = str(day)
        item = {'date': day, 'security_id': key, 'reason': reason,
                'positive_exact_cta': positive(cta.get((date.fromisoformat(day), key))),
                'positive_exact_published_path': (day, key) in positive_paths}
        bridge = bridges.get(key)
        if bridge and bridge['first_session'] <= day:
            location = pd.Timestamp(day), bridge['new_id']
            found = location in marks.index and positive(marks.at[location, MARK])
            item.update(bridge, status='successor_mark_requires_continuity' if found else 'successor_mark_missing')
            if found:
                item['native_successor_close_usd'] = marks.at[location, MARK]
        elif item['positive_exact_cta'] or item['positive_exact_published_path']:
            item['status'] = 'same_key_local_price_requires_basis_acceptance'
        else:
            item['status'] = 'new_nominal_price_or_basis_evidence_required'
        yield item


def compare_counts(before, after, accepted):
    result = {}
    for horizon in HORIZONS:
        result[horizon] = by_support = {}
        for group in readiness.SUPPORTS:
            old, new = before[horizon][group], after[horizon][group]
            if (json.loads(json.dumps(old['gaps'], default=str)) != accepted[horizon][group]['gaps']
                    or old['positions_possible'] != new['positions_possible']):
                raise ValueError(f'{horizon}/{group}: сменилась принятая поддержка')
            by_support[group] = {
                'possible_position_keys': old['positions_possible'],
                'missing_marks_before_after': [len(row['gaps'].get('nominal_close', ())) for row in (old, new)],
                'corporate_gaps_before_after': [len(row['gaps'].get('corporate_terms', ())) for row in (old, new)],
            }
    return result


def calculate():
    protocol = lock(HERE / 'PROTOCOL.md', PROTOCOL_SHA)
    baseline = lock(BASELINE, BASELINE_SHA)
    accepted = load_json(BASELINE)
    rule = load_json(readiness.checks.RULE)
    tape, windows = readiness.source_tape(readiness.FIRST, readiness.LAST, rule)
    marks, events, _, clocks, _, cta, _, trading, _, _ = tape
    features, holder = readiness.checks.read_datapoints()
    schedule_before, schedule = readiness.schedule_report(tape, windows, rule, features, holder)
    if json.loads(json.dumps(schedule_before, default=str)) != accepted['signals']:
        raise ValueError('Исходные корзины, входы и календарь изменились')
    days = sorted(clocks)
    before = readiness.potential_holds(tape, days, schedule, {}, {})
    evidence = accepted['retention_to_year_end']['wide']['matching_evidence']
    sources, reference_files = source_rows(evidence, {row['path']: row['sha256']
                                                     for row in accepted['readiness_reference_files']})
    prices, applied_marks, skipped_marks = apply_marks(marks, trading, evidence['valuation_matches'], sources)
    amended_events, applied_cash, deferred, confirmed = apply_cash(events, evidence['corporate_gaps'], sources)
    adjusted = (prices, amended_events, *tape[2:])
    after = readiness.potential_holds(adjusted, days, schedule, {}, {})
    schedule_after, after_sets = readiness.schedule_report(adjusted, windows, rule, features, holder)
    if schedule != after_sets or any(new is not old for old, new in zip(tape[2:], adjusted[2:], strict=True)):
        raise ValueError('Изменились календарь, торговые ключи или корзины')
    for signal, old_row in schedule_before.items():
        for group in readiness.SUPPORTS:
            old, new = old_row[group], schedule_after[signal][group]
            if (old['all_conditions'] != new['all_conditions']
                    or old['potential_off_roster_sales']['all_conditions'] != new['potential_off_roster_sales']['all_conditions']):
                raise ValueError(f'{signal}/{group}: изменился модельный торговый допуск')
    counts = compare_counts(before, after, accepted)
    baseline_gaps = before['retention_to_year_end']['wide']['gaps']
    residual_gaps = after['retention_to_year_end']['wide']['gaps']
    for label, reported in (('nominal_close', applied_marks), ('corporate_terms', applied_cash)):
        removed = {(str(row[0]), row[1]) for row in baseline_gaps[label]}
        remaining = {(str(row[0]), row[1]) for row in residual_gaps.get(label, ())}
        restored = {(row[0], row[1]) for row in reported} if label == 'nominal_close' else {
            (row['date'], row['security_id']) for row in reported}
        if remaining - removed or removed - remaining != restored:
            raise ValueError(f'{label}: множество фактически устраненных пробелов расходится')
    residual = list(probe_residual(residual_gaps.get('nominal_close', ()), marks, cta))
    return {
        'inputs': [baseline, protocol, file_info(Path(__file__)), *reference_files,
                   *map(file_info, (MOVES, PATHS, VFC))],
        'counts': counts, 'native_positive_marks_preserved': int(marks[MARK].map(positive).sum()),
        'native_confirmed_cash_events_preserved': confirmed,
        'calendars_baskets_and_trade_support_unchanged': True,
        'valuation_only_marks': applied_marks, 'unapplied_valuation_candidates': skipped_marks,
        'supplemental_cash_events': applied_cash, 'deferred_events_with_terms': deferred,
        'additional_vfc_terms_not_applied': {'parent': 'CUSIP.918204108', 'effective_trade_date': '2019-05-23',
                                             'ktb_per_vfc': '1/7', 'receipt': file_info(VFC)['path']},
        'remaining_corporate_gaps': residual_gaps.get('corporate_terms', ()),
        'residual_price_counts': dict(Counter(row['status'] for row in residual)),
        'residual_prices': residual,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), indent=2, ensure_ascii=False, default=str, allow_nan=False) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Дополнения ленты 2019 разошлись с квитанцией\n')
    else:
        print('Дополнения ленты 2019 совпали')


if __name__ == '__main__':
    main()
