"""Count potential hold valuations using already published successor prices."""

import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage.identity import IdentityBridge
from research.algorithm_growth.round6.identity_bridge import run as identity_receipt
from research.mop_dynamic_policy.transfer_data_repairs_2019 import run as repairs
from research.mop_dynamic_policy.transfer_inputs_2019 import run as readiness
from tools.data_foundation.s04_close_paths import MARKS as NOMINAL_SIGNALS
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA = 'baf59ee0076cfb0adbdfab82e00e945cc5ff309a6245e28af2c360862ca0cbd7'
FALLBACK_SHA = '5a2b48097220a6d37acad30a6e0a44a0afe20c2e79d7351df0a4776081da0d26'
REPAIRED = repairs.HERE / 'result.json'
REPAIRED_SHA = '15ef145abe9af4a366b4cfbebcbcac5c8c299f8da52c7145ff682bdd6f14e750'
IDENTITY = identity_receipt.HERE / 'result.json'
MARK = repairs.MARK


def held_sets(days, schedule):
    groups = {horizon: {name: defaultdict(set) for name in readiness.SUPPORTS} for horizon in repairs.HORIZONS}
    for number, (execution, baskets) in enumerate(schedule):
        end = schedule[number + 1][0] if number + 1 < len(schedule) else days[-1]
        for day in days:
            if day >= execution:
                for name, issues in baskets.items():
                    groups['retention_to_year_end'][name][day].update(issues)
                    if day <= end:
                        groups['between_executions'][name][day].update(issues)
    return groups


def check_dated_bridge(bridge):
    for move in bridge.moves:
        prior = move.first_session - timedelta(days=1)
        if (move.policy != 'native' or bridge.issue(prior, move.old_id) != move.old_id
                or bridge.issue(move.first_session, move.old_id) != move.new_id
                or bridge.apply_at_open(prior, {move.old_id}) != {move.old_id}
                or bridge.apply_at_open(move.first_session, {move.old_id}) != {move.new_id}
                or bridge.day_sets({move.first_session: {move.old_id, move.new_id}}) != {
                    move.first_session: {move.new_id}}):
            raise ValueError(f'{move.ticker}: отображение до или после перехода разошлось')


def successors_on_gaps(bridge, missing, raw_marks, published):
    verified = []
    for day, old, reason in missing:
        new = bridge.issue(day, old)
        if old == new:
            continue
        location = pd.Timestamp(day), new
        if location not in raw_marks.index or not repairs.positive(raw_marks.at[location, MARK]):
            raise ValueError(f'{day}/{new}: отсутствует штатная оценка преемника')
        price = Decimal(str(raw_marks.at[location, MARK]))
        status = raw_marks.at[location, 'quote_status']
        if (price, status) != published[str(day), new] or status == repairs.VALUATION_ONLY:
            raise ValueError(f'{day}/{new}: статус или цена преемника расходятся с выпуском S04')
        verified.append({'date': day, 'old_id': old, 'new_id': new, 'native_close_usd': price,
                         'native_quote_status': status, 'old_gap_reason': reason})
    return verified


def audit_holds(bridge, days, schedule, tape, native_marks, published, repaired):
    marks, events = tape[:2]
    predecessors = {move.new_id: move.old_id for move in bridge.moves}
    snapshots = {}
    for horizon, supports in held_sets(days, schedule).items():
        snapshots[horizon] = results = {}
        for name, raw in supports.items():
            before = readiness.checks.mark_checks(marks, events, days, raw)
            canonical = bridge.day_sets(raw)
            after = readiness.checks.mark_checks(marks, events, days, canonical)
            gaps = before['gaps'].get('nominal_close', ())
            remaining = after['gaps'].get('nominal_close', ())
            verified = successors_on_gaps(bridge, gaps, native_marks, published)
            untouched = {tuple(row) for row in gaps if bridge.issue(row[0], row[1]) == row[1]}
            remaining_keys = {tuple(row) for row in remaining}
            if not untouched <= remaining_keys:
                raise ValueError(f'{horizon}/{name}: изменился посторонний исходный пробел')
            continuity_gaps = []
            for day, new, reason in sorted(remaining_keys - untouched):
                old = predecessors.get(new)
                loc = pd.Timestamp(day), old
                if old not in raw[day] or loc not in marks.index or not repairs.positive(marks.at[loc, MARK]):
                    raise ValueError(f'{horizon}/{name}/{day}/{new}: дополнительный пробел вне перехода')
                continuity_gaps.append({'date': day, 'old_id': old, 'new_id': new,
                                        'reason_successor_price_missing': reason,
                                        'old_close_used_only_by_previous_audit': marks.at[loc, MARK]})
            unmodified_events = before['gaps'].get('corporate_terms', [])
            if unmodified_events != after['gaps'].get('corporate_terms', []):
                raise ValueError(f'{horizon}/{name}: нельзя считать пробел права закрытым ценовым переходом')
            accepted = repaired['counts'][horizon][name]
            if (len(gaps) != accepted['missing_marks_before_after'][-1]
                    or before['positions_possible'] != accepted['possible_position_keys']
                    or len(unmodified_events) != accepted['corporate_gaps_before_after'][-1]
                    or (name == 'basket' and raw != canonical)):
                raise ValueError(f'{horizon}/{name}: расходится поддержка принятой ленты')
            results[name] = {
                'position_keys_before_after': [before['positions_possible'], after['positions_possible']],
                'positive_marks_before_after': [before['positive_mark'], after['positive_mark']],
                'missing_marks_before_after': [len(gaps), len(remaining)],
                'corporate_gaps_before_after': [len(unmodified_events)] * 2,
                'keys_remapped': sum(bridge.issue(day, key) != key for day, keys in raw.items() for key in keys),
                'same_day_aliases_counted_once': sum(len(keys) - len(canonical[day]) for day, keys in raw.items()),
                'native_successor_marks_of_removed_gaps': verified, 'unchanged_original_price_gaps': sorted(untouched),
                'newly_visible_successor_price_gaps': continuity_gaps,
            }
    return snapshots


def provenance_fallback(snapshots, bridge, overlaps, tape):
    marks, _, _, _, _, _, halts, trading, _, _ = tape
    old_ids = sorted(bridge.by_old)
    published = pd.read_parquet(identity_receipt.NATIVE, columns=[
        'signal_date', 'security_id', 'date', MARK, 'quote_status', 'basis_failure',
    ], filters=[('security_id', 'in', old_ids)]).set_index(['date', 'security_id', 'signal_date'], verify_integrity=True)
    anchors = pd.read_parquet(NOMINAL_SIGNALS, columns=[
        'signal_date', 'security_id', 'source_symbol', 'v1_security_id', 'nominal_mark_admitted',
        'latest_anchor_session',
    ], filters=[('security_id', 'in', old_ids)]).set_index(['signal_date', 'security_id'], verify_integrity=True)
    primary = list(snapshots['retention_to_year_end']['wide']['newly_visible_successor_price_gaps'])
    qualified, refused = {}, []
    for row in primary:
        day, old_id, new_id = row['date'], row['old_id'], row['new_id']
        observation = pd.Timestamp(day), old_id
        signal = pd.Timestamp(marks.at[observation, 'signal_date'])
        move = bridge.by_old[old_id]
        price = marks.at[observation, MARK]
        source = published.loc[(*observation, signal)] if (*observation, signal) in published.index else None
        anchor_key = signal, old_id
        anchor = anchors.loc[anchor_key] if anchor_key in anchors.index else None
        if bridge.issue(day, old_id) != new_id or not overlaps[move.ticker]['overlapping_known_prices']:
            reason = 'bridge_date_or_quote_overlap_missing'
        elif ((day, new_id) in trading or (day, new_id) in halts
              or ((pd.Timestamp(day), new_id) in marks.index
                  and repairs.positive(marks.at[(pd.Timestamp(day), new_id), MARK]))):
            reason = 'successor_has_native_quote_or_market_state'
        elif (source is None or source[MARK] != price or not repairs.positive(price) or source.basis_failure
              or source.quote_status != 'conditional_nominal_vendor_close'
              or source.quote_status != marks.at[observation, 'quote_status']):
            reason = 'exact_legacy_s04_price_or_basis_unconfirmed'
        elif (anchor is None or not anchor.nominal_mark_admitted or anchor.source_symbol != move.ticker
              or pd.isna(anchor.v1_security_id)
              or not (pd.Timestamp(anchor.latest_anchor_session) <= signal < pd.Timestamp(day))):
            reason = 'legacy_signal_symbol_or_anchor_unconfirmed'
        else:
            qualified[day, new_id] = {'date': day, 'canonical_id': new_id, 'source_legacy_id': old_id,
                                      'conditional_valuation_close_usd': Decimal(str(price)),
                                      'source_signal': signal.date(), 'source_symbol': anchor.source_symbol,
                                      'provider_security_id': anchor.v1_security_id,
                                      'source_quote_status': source.quote_status}
            continue
        refused.append({'date': day, 'new_id': new_id, 'old_id': old_id, 'reason': reason})
    counts = {}
    for horizon, groups in snapshots.items():
        counts[horizon] = {}
        for name, report in groups.items():
            ambiguous = {(row['date'], row['new_id']) for row in report['newly_visible_successor_price_gaps']}
            resolved = len(ambiguous & qualified.keys())
            counts[horizon][name] = {'conditional_valuation_only_rows': resolved,
                                     'strict_missing_rows': report['missing_marks_before_after'][-1],
                                     'missing_rows_with_conditional_fallback':
                                     report['missing_marks_before_after'][-1] - resolved}
    return {'counts': counts, 'qualified': list(qualified.values()), 'rejected': refused}


def legacy_events(bridge, observations, events):
    result = []
    for move in bridge.moves:
        for text in observations[move.ticker]['old_event_dates_observed']:
            day = date.fromisoformat(text)
            action = events[day][move.old_id]
            result.append({'date': day, 'old_id': move.old_id, 'new_id': move.new_id,
                           'ticker': action.source_symbol, 'event_type': action.event_type,
                           'cash_usd': action.cash_usd if pd.notna(action.cash_usd) else None,
                           'payable_on': None if pd.isna(action.payable_on) else pd.Timestamp(action.payable_on).date(),
                           'cash_failure': bool(action.cash_failure), 'basis_failure': bool(action.basis_failure),
                           'corresponding_successor_event': move.new_id in events[day]})
    return result


def calculate():
    protocol = repairs.lock(HERE / 'PROTOCOL.md', PROTOCOL_SHA)
    fallback_protocol = repairs.lock(HERE / 'FALLBACK_PROTOCOL.md', FALLBACK_SHA)
    repair_input = repairs.lock(REPAIRED, REPAIRED_SHA)
    baseline = repairs.lock(repairs.BASELINE, repairs.BASELINE_SHA)
    identity = load_json(IDENTITY)
    identity_inputs = [repairs.lock(path, identity['source_sha256'][path.name])
                       for path in (identity_receipt.MOVES, identity_receipt.NATIVE, identity_receipt.CONFLICTS)]
    bridge = IdentityBridge.read(identity_receipt.MOVES)
    check_dated_bridge(bridge)
    rule = load_json(readiness.checks.RULE)
    raw, windows = readiness.source_tape(readiness.FIRST, readiness.LAST, rule)
    marks, events, _, clocks, _, _, _, trading, _, _ = raw
    features, holder = readiness.checks.read_datapoints()
    signals, schedule = readiness.schedule_report(raw, windows, rule, features, holder)
    accepted = load_json(repairs.BASELINE)
    if json.loads(json.dumps(signals, default=str)) != accepted['signals']:
        raise ValueError('Изменились принятые 12 сигналов или корзины')
    moves = bridge.check_inputs(marks, events, {day: set(names) for day, (names, _) in windows.items()},
                                market_keys=trading)
    for move in bridge.moves:
        observed = moves[move.ticker]
        observed['old_event_dates_observed'] = observed.pop('old_event_dates_remapped')
        observed['old_signal_dates_observed'] = observed.pop('old_nomination_dates_remapped')
        observed['shares_after_per_before'] = 1
        observed['primary_source_url'] = move.source_url
    evidence = accepted['retention_to_year_end']['wide']['matching_evidence']
    sources, proofs = repairs.source_rows(evidence, {row['path']: row['sha256']
                                                    for row in accepted['readiness_reference_files']})
    amended, point_receipt, _ = repairs.apply_marks(marks, trading, evidence['valuation_matches'], sources)
    amended_events, cash_receipt, _, _ = repairs.apply_cash(events, evidence['corporate_gaps'], sources)
    repaired = load_json(REPAIRED)
    if (point_receipt != repaired['valuation_only_marks']
            or json.loads(json.dumps(cash_receipt, default=str)) != repaired['supplemental_cash_events']):
        raise ValueError('Разошлось предыдущее принятое дополнение 2019')
    tape = amended, amended_events, *raw[2:]
    snapshots = audit_holds(bridge, sorted(clocks), schedule, tape, marks,
                            identity_receipt.native_successor_prices(bridge), repaired)
    wide = snapshots['retention_to_year_end']['wide']
    covered = {(str(row['date']), row['old_id']) for row in wide['native_successor_marks_of_removed_gaps']}
    expected = {(row['date'], row['security_id']) for row in repaired['residual_prices']
                if row['status'] == 'successor_mark_requires_continuity'}
    if covered != expected or len(covered) != 126 or len(wide['unchanged_original_price_gaps']) != 57:
        raise ValueError('Список 126 сопоставлений или 57 оставшихся ключей разошелся')
    return {
        'inputs': [protocol, fallback_protocol, baseline, repair_input, file_info(IDENTITY), file_info(Path(__file__)),
                   file_info(NOMINAL_SIGNALS), *identity_inputs, *proofs],
        'calendar_marks': len(clocks), 'signals': len(signals),
        'identity_transfers_checked': moves,
        'legacy_events_inventory_no_new_postings': legacy_events(bridge, moves, events),
        'nominal_mark_source_unchanged': True, 'new_quote_rows': 0, 'new_trade_keys_orders_or_entitlements': 0,
        'previously_fixed_baskets_unchanged': True, 'counts': snapshots,
        'wide_recovered_by_old_id': dict(Counter(row['old_id'] for row in wide['native_successor_marks_of_removed_gaps'])),
        'wide_residual_by_security_id': dict(Counter(row[1] for row in wide['unchanged_original_price_gaps'])),
        'conditional_provenance_fallback': provenance_fallback(snapshots, bridge, moves, raw),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Оценка преемников за 2019 разошлась с квитанцией\n')
    else:
        print('Оценка преемников за 2019 совпала')


if __name__ == '__main__':
    main()
