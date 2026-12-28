"""Inventory-support audit for released dated S02/S04 development sources."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd


HERE = Path(__file__).resolve().parent
S02 = Path('research/data_foundation/s02')
DAILY = Path('research/data_foundation/s02_daily')
CON = Path('research/stages/s04/cash_continuity')


def digest(path: Path) -> str:
    value = sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024**2), b''):
            value.update(block)
    return value.hexdigest()


def day_groups(keys):
    result = defaultdict(set)
    for day, issue in keys:
        result[day].add(issue)
    return dict(result)


def roster_by_execution(repo, signals, sessions, start, cutoff, history_count):
    s02 = pd.read_parquet(repo / S02 / 'admissions.parquet', columns=[
        'signal_date', 'security_id', 'ticker', 'provider_ticker', 'signal_at_utc', 'membership_available_at_utc',
        'ticker_known_at_utc', 'cusip_known_at_utc',
    ])
    s02 = s02.loc[s02.signal_date.between(start, cutoff)]
    windows = s02.merge(pd.read_parquet(repo / DAILY / 'development_signal_windows.parquet'),
                        on=['signal_date', 'security_id', 'provider_ticker'], validate='one_to_one')
    paths = pd.read_parquet(repo / DAILY / 'development_warmup_closes.parquet', columns=[
        'session_date', 'provider_ticker', 'adjusted_close_archive', 'assumed_available_at_utc',
    ])
    assert not paths.duplicated(['session_date', 'provider_ticker']).any()
    bars = paths.pivot(index='session_date', columns='provider_ticker', values='adjusted_close_archive')
    known = paths.pivot(index='session_date', columns='provider_ticker', values='assumed_available_at_utc')
    where = {d: i for i, d in enumerate(sessions)}
    nominations, source_counts = {}, []
    for stamp, roster in sorted(signals.items()):
        stamp = pd.Timestamp(stamp)
        ix = where.get(stamp)
        if not start <= stamp < cutoff or ix is None or ix + 1 >= len(sessions):
            continue
        assert ix + 1 >= history_count
        expected = sessions[ix + 1]
        assert roster.next_scheduled_session.eq(expected).all()
        assert roster.signal_at_utc.nunique() == 1
        clock = roster.signal_at_utc.iloc[0]
        lookback = sessions[ix + 1 - history_count:ix + 1]
        rows = windows.loc[windows.signal_date.eq(stamp) & windows.security_id.isin(roster.security_id)].copy()
        timestamps = ['membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc']
        dated_symbol = rows.security_id.map(roster.set_index('security_id').source_symbol)
        rows = rows.loc[
            rows.ticker.eq(dated_symbol) & rows.signal_at_utc.eq(clock) & rows[timestamps].le(clock).all(axis=1)
            & rows.first_session.le(lookback[0])
        ]
        bars_in_window = bars.reindex(index=lookback, columns=rows.provider_ticker.unique())
        known_in_window = known.reindex_like(bars_in_window)
        valid = (np.isfinite(bars_in_window) & bars_in_window.gt(0) & known_in_window.le(clock)).all()
        good_by_ticker = rows.loc[rows.provider_ticker.map(valid).fillna(False).astype(bool)]
        marks = roster.set_index('security_id').close_nominal_candidate_usd
        valid_marks = set(marks.loc[np.isfinite(marks) & marks.gt(0)].index)
        candidates = set(good_by_ticker.security_id) & valid_marks
        nominations[expected.date()] = candidates
        source_counts.append({'signal': str(stamp.date()), 'execution': str(expected.date()),
                              'native_nominal_count': len(roster), 'joint_point_in_time_count': len(candidates)})
    anchors = pd.read_parquet(
        repo / 'research/stage_close/s04_causal/nominal_signal_marks.parquet',
        columns=['signal_date', 'signal_at_utc', 'latest_anchor_published_at_utc', 'nominal_mark_admitted'],
    )
    anchors = anchors.loc[anchors.signal_date.between(start, cutoff) & anchors.nominal_mark_admitted]
    assert anchors.latest_anchor_published_at_utc.le(anchors.signal_at_utc).all()
    return nominations, source_counts


def cash_supplement(repo, actions, additional_terms=()):
    overrides = pd.read_csv(repo / CON / 'cash_overlay.csv', parse_dates=['date', 'pay_date'])
    if additional_terms:
        extra = [pd.read_csv(path, parse_dates=['date', 'pay_date']) for path in additional_terms]
        overrides = pd.concat([overrides, *extra], ignore_index=True)
    assert not overrides.duplicated(['date', 'security_id']).any()
    restored, absent, already = 0, 0, 0
    for row in overrides.itertuples(index=False):
        day = row.date.date()
        entries = actions.get(day, {})
        original = entries.get(row.security_id)
        if original is None:
            absent += 1
            continue
        assert original.source_symbol == row.symbol
        if not original.cash_failure:
            assert original.payable_on == row.pay_date and original.cash_usd == row.amount_usd
            already += 1
            continue
        assert original.event_type == 'dividends' and original.split_ratio == 1 and not original.basis_failure
        assert row.pay_date >= row.date and row.amount_usd > 0 and str(row.source_url).startswith('https://')
        status = ('confirmed_nominal_cash_from_exchange' if str(row.evidence_grade).startswith('exchange_')
                  else 'confirmed_nominal_cash_from_issuer')
        entries[row.security_id] = original._replace(cash_failure=False, payable_on=row.pay_date, cash_usd=row.amount_usd,
                                                     event_evidence=row.source_url, cash_source_grade=row.evidence_grade,
                                                     event_status=status)
        restored += 1
    return {'cash_terms_applied': restored, 'cash_terms_already_resolved': already, 'cash_terms_absent_from_tape': absent}


def reject_unresolved_cash_flags(actions, paths):
    reviewed = pd.concat([pd.read_csv(path, parse_dates=['date']) for path in paths], ignore_index=True)
    if reviewed.duplicated(['date', 'security_id']).any():
        raise ValueError('Duplicate reviewed cash flags')
    corrections = []
    for row in reviewed.itertuples(index=False):
        entries = actions.get(row.date.date(), {})
        event = entries.get(row.security_id)
        if (event is None or event.source_symbol != row.symbol or event.event_type != 'dividends'
                or not event.cash_failure or event.basis_failure or event.split_ratio != 1
                or event.cash_usd != 0 or not pd.isna(event.payable_on)
                or not str(row.source_url).startswith('https://')):
            raise ValueError(f'Cash flag is not a standalone unresolved dividend: {row.date} {row.security_id}')
        corrections.append((entries, row.security_id, event._replace(
            cash_failure=False, event_status='rejected_vendor_dividend', event_evidence=row.source_url,
            cash_source_grade='issuer_statement_reconciliation',
        )))
    for entries, issue, correction in corrections:
        entries[issue] = correction
    return len(corrections)


def split_supplement(actions, terms_path, valuation):
    terms = pd.read_csv(terms_path, parse_dates=['date'])
    assert not terms.duplicated(['date', 'security_id']).any()
    for row in terms.itertuples(index=False):
        day = row.date.date()
        assert row.security_id in valuation.get(day, set())
        assert np.isfinite(row.ratio) and row.ratio == int(row.ratio) and row.ratio > 1
        assert str(row.source_url).startswith('https://')
        original = actions[day][row.security_id]
        assert original.source_symbol == row.symbol and original.event_type == 'splits'
        assert original.basis_failure and not original.cash_failure and original.cash_usd == 0
        assert original.split_ratio == 1
        actions[day][row.security_id] = original._replace(
            basis_failure=False, split_ratio=row.ratio, event_evidence=row.source_url,
            event_status='confirmed_forward_split_for_holdings',
        )


@dataclass
class Layer:
    marks: dict
    bad_rights: dict
    buy_eligible: dict
    sell_eligible: dict
    can_block: dict
    not_openable: dict


def unresolved_right(day, event):
    return (event.cash_failure or event.basis_failure or not np.isfinite(event.split_ratio)
            or event.split_ratio <= 0 or
            (event.cash_usd > 0 and (pd.isna(event.payable_on) or pd.Timestamp(event.payable_on).date() < day)))


def layer_of(marks, actions, buy, trade, halts, identity=None):
    quotes = marks.nominal_close_candidate_usd
    quotes = quotes.loc[np.isfinite(quotes) & quotes.gt(0)]
    fresh = day_groups((stamp.date(), issue) for stamp, issue in quotes.index)
    bad, blocked = defaultdict(set), defaultdict(set)
    for day, entries in actions.items():
        for issue, event in entries.items():
            if unresolved_right(day, event):
                bad[day].add(issue)
                blocked[day].add(issue)
            if event.split_ratio != 1:
                blocked[day].add(issue)
    if identity is not None:
        fresh = identity.market_days(fresh)
        bad, blocked = (identity.day_sets(table) for table in (bad, blocked))
        buy, trade, halts = (identity.market_keys(keys) for keys in (buy, trade, halts))
    return Layer(fresh, dict(bad), day_groups(buy - halts), day_groups(trade - halts), day_groups(halts), dict(blocked))


def witness_missing(counters, examples, all_keys, name, day, missing):
    counters[name] += len(missing)
    if not missing:
        return
    all_keys[name].update((day, issue) for issue in missing)
    if name not in examples:
        examples[name] = {'date': str(day), 'security_id': min(missing)}


def valuation_days(paths):
    if not paths:
        return {}
    columns = ['date', 'security_id', 'nominal_close_usd', 'scope', 'execution_allowed']
    marks = pd.concat([pd.read_csv(path, usecols=columns, parse_dates=['date']) for path in paths],
                      ignore_index=True)
    assert not marks.duplicated(['date', 'security_id']).any()
    assert marks.date.notna().all() and marks.security_id.notna().all()
    assert marks.scope.eq('valuation_only').all() and marks.execution_allowed.eq(False).all()
    assert (np.isfinite(marks.nominal_close_usd) & marks.nominal_close_usd.gt(0)).all()
    return day_groups(zip(marks.date.dt.date, marks.security_id, strict=True))


def inspect(sessions, nominations, layer, releases, universal_gaps, valuation=None, identity=None,
            observe_hold=None):
    counts = Counter(dict.fromkeys([
        'new_roster_missing_trade_state', 'new_roster_missing_execution_mark', 'new_roster_unresolved_execution_right',
        'new_roster_candidate_close_checks', 'new_roster_missing_daily_mark',
        'new_roster_unresolved_daily_right', 'entry_count', 'added_roster_names', 'removed_roster_names',
        'possible_hold_close_checks', 'possible_hold_missing_mark', 'possible_hold_unresolved_right',
        'possible_off_roster_checks', 'possible_off_roster_missing_mark', 'possible_off_roster_unresolved_right',
        'off_roster_scheduled_close_checks', 'off_roster_missing_trade_state', 'off_roster_missing_reference_for_sale',
        'settlement_schedule_gaps',
    ], 0))
    active, ever_openable, examples = set(), set(), {}
    widths, switches = [], []
    observed = {} if observe_hold is not None and isinstance(observe_hold[0], (set, frozenset)) else None
    for day in sessions:
        if identity is not None:
            active = identity.apply_at_open(day, active)
            ever_openable = identity.apply_at_open(day, ever_openable)
        if observe_hold is not None:
            if isinstance(observe_hold[0], (set, frozenset)) and day in observe_hold[0]:
                observed[str(day)] = observe_hold[1] in ever_openable
            elif day == observe_hold[0]:
                observed = observe_hold[1] in ever_openable
        fresh = layer.marks.get(day, set())
        valued = fresh | valuation.get(day, set()) if valuation else fresh
        bad = layer.bad_rights.get(day, set())
        if day in nominations:
            old, active = active, nominations[day]
            if widths:
                counts['added_roster_names'] += len(active - old)
                counts['removed_roster_names'] += len(old - active)
                switches.append(active != old)
            widths.append(len(active))
            buy = layer.buy_eligible.get(day, set())
            sell = layer.sell_eligible.get(day, set())
            halt = layer.can_block.get(day, set())
            witness_missing(counts, examples, universal_gaps, 'new_roster_missing_trade_state', day,
                            active - (buy | halt))
            witness_missing(counts, examples, universal_gaps, 'new_roster_missing_execution_mark', day, active - fresh)
            witness_missing(counts, examples, universal_gaps, 'new_roster_unresolved_execution_right', day, active & bad)
            incumbents = ever_openable - active
            counts['off_roster_scheduled_close_checks'] += len(incumbents)
            witness_missing(counts, examples, universal_gaps, 'off_roster_missing_trade_state', day,
                            incumbents - (sell | halt))
            witness_missing(counts, examples, universal_gaps, 'off_roster_missing_reference_for_sale', day,
                            incumbents & (sell - fresh))
            new = (active & buy & fresh) - layer.not_openable.get(day, set())
            counts['entry_count'] += len(new)
            counts['settlement_schedule_gaps'] += int(day not in releases)
        else:
            new = set()
        counts['new_roster_candidate_close_checks'] += len(active)
        witness_missing(counts, examples, universal_gaps, 'new_roster_missing_daily_mark', day, active - valued)
        witness_missing(counts, examples, universal_gaps, 'new_roster_unresolved_daily_right', day, active & bad)
        counts['possible_hold_close_checks'] += len(ever_openable)
        witness_missing(counts, examples, universal_gaps, 'possible_hold_missing_mark', day, ever_openable - valued)
        witness_missing(counts, examples, universal_gaps, 'possible_hold_unresolved_right', day, ever_openable & bad)
        carry = ever_openable - active
        counts['possible_off_roster_checks'] += len(carry)
        witness_missing(counts, examples, universal_gaps, 'possible_off_roster_missing_mark', day, carry - valued)
        witness_missing(counts, examples, universal_gaps, 'possible_off_roster_unresolved_right', day, carry & bad)
        ever_openable |= new
    execution_complete = bool(widths and min(widths) and not any(counts[name] for name in (
        'new_roster_missing_trade_state', 'new_roster_missing_execution_mark',
        'new_roster_unresolved_execution_right', 'settlement_schedule_gaps',
    )))
    optimistic = execution_complete and not any(counts[key] for key in (
        'new_roster_missing_daily_mark', 'new_roster_unresolved_daily_right',
    ))
    conservative = execution_complete and not any(counts[key] for key in (
        'possible_hold_missing_mark', 'possible_hold_unresolved_right', 'off_roster_missing_trade_state',
        'off_roster_missing_reference_for_sale',
    ))
    return {'monthly_opportunities': len(widths), 'min_dated_candidates': min(widths, default=0),
            'max_dated_candidates': max(widths, default=0), 'roster_changes': sum(switches),
            'distinct_potential_holdings': len(ever_openable), 'entry_support_complete': execution_complete,
            'optimistic_own_roster_support_complete': optimistic, 'conservative_inventory_support_complete': conservative,
            'counts': dict(counts), 'first_failure_witnesses': examples,
            **({'possible_hold_before_open': observed} if observe_hold is not None else {})}


def disjoint(windows):
    ends, chosen = None, []
    for start, end in sorted(windows, key=lambda t: t[1]):
        if ends is None or start >= ends:
            chosen.append([str(start), str(end)])
            ends = end
    return chosen


def run(repo, protocol, additional_terms=(), valuation_paths=(), include_missing_hold_marks=False,
        identity_path=None, observe_hold=None, split_terms=None, include_missing_trade_states=False,
        include_all_gap_keys=False, rejected_cash_flags=(), window_gap_kinds=()):
    sys.path.insert(0, str(repo))
    from tools.data_foundation import s04_close_replay as native
    from tools.data_foundation import s04_replay_continuity as continuity

    start, cutoff = map(pd.Timestamp, [protocol['origin_from'], protocol['development_cutoff']])
    horizon = protocol['return_sessions']
    base_marks, actions, signals, _, releases, tape, halts, trade, _, native_inputs = native.load_inputs(False)
    calendar = pd.read_csv(native.SESSIONS, parse_dates=['session_date'])
    exchange_dates = set(calendar.session_date.dt.date)
    releases = {trade_date: release_date for trade_date, release_date in releases.items()
                if release_date in exchange_dates and release_date > trade_date}
    calendar = calendar.loc[calendar.session_date.le(cutoff)].sort_values('session_date')
    assert calendar.session_date.is_unique
    sessions = pd.DatetimeIndex(calendar.session_date)
    known_nominations, widths = roster_by_execution(repo, signals, sessions, start, cutoff, protocol['historical_closes'])
    nominations = {day.date(): known_nominations.get(day.date(), set()) for day in sessions[1:]
                   if day >= start and calendar.is_month_end.iloc[sessions.get_loc(day) - 1]}
    buy = set(trade)
    base = layer_of(base_marks, actions, buy, trade, halts)
    expanded, continuity_counts = continuity.extend_positions(base_marks, actions, tape, halts, trade)
    extras = cash_supplement(repo, actions, additional_terms)
    if rejected_cash_flags:
        rejected_count = reject_unresolved_cash_flags(actions, rejected_cash_flags)
    identity = None
    diagnostics = {}
    extended_nominations = nominations
    identity_paths = (identity_path,) if isinstance(identity_path, Path) else tuple(identity_path or ())
    if identity_paths:
        from research.algorithm_growth.round6.coverage.identity import IdentityBridge

        identity = IdentityBridge(move for path in identity_paths for move in IdentityBridge.read(path).moves)
        assert all(pd.Timestamp(move.first_session) in sessions for move in identity.moves)
        extended_nominations = identity.day_sets(nominations)
    valuation = valuation_days(valuation_paths)
    split_paths = (split_terms,) if isinstance(split_terms, Path) else tuple(split_terms or ())
    for path in split_paths:
        split_supplement(actions, path, valuation)
    extended = layer_of(expanded, actions, buy, trade, halts, identity)
    if identity is not None:
        diagnostics = identity.check_inputs(expanded, actions, nominations, valuation, buy | trade | halts)
        assert valuation == identity.day_sets(valuation)

    unique_gap_keys = {'s04': defaultdict(set), 'continuity_and_cash': defaultdict(set)}
    combined_gaps = unique_gap_keys['continuity_and_cash']
    rows, session_uses = [], Counter()
    for i in np.flatnonzero(calendar.is_month_end & calendar.session_date.ge(start)):
        if i + horizon >= len(sessions):
            continue
        interval = sessions[i + 1:i + 1 + horizon].date.tolist()
        assert len(interval) == horizon and interval[0] in nominations
        session_uses.update(interval)
        window_gaps = defaultdict(set) if window_gap_kinds else combined_gaps
        stats = {
            's04': inspect(interval, nominations, base, releases, unique_gap_keys['s04']),
            'continuity_and_cash': inspect(interval, extended_nominations, extended, releases,
                                           window_gaps, valuation, identity, observe_hold),
        }
        row = {'origin': str(sessions[i].date()), 'terminal': str(interval[-1]), 'layers': stats}
        if window_gap_kinds:
            for kind, keys in window_gaps.items():
                combined_gaps[kind].update(keys)
            counts = stats['continuity_and_cash']['counts']
            if not all(kind in counts for kind in window_gap_kinds):
                raise ValueError('Unknown per-window gap kind')
            row['continuity_and_cash_gap_keys'] = {
                kind: [(str(day), issue) for day, issue in sorted(window_gaps[kind])]
                for kind in window_gap_kinds
            }
        rows.append(row)
    evidence = {'origin_windows': len(rows),
                'maximum_disjoint_return_windows': disjoint([(x['origin'], x['terminal']) for x in rows]),
                'session_overlap': {'unique_return_sessions': len(session_uses),
                                    'overlapping_return_sessions': sum(n > 1 for n in session_uses.values()),
                                    'window_session_observations': sum(session_uses.values()),
                                    'max_windows_sharing_session': max(session_uses.values(), default=0)},
                'counts_by_layers': {}}
    completeness = ('entry_support_complete', 'optimistic_own_roster_support_complete',
                    'conservative_inventory_support_complete')
    for name in unique_gap_keys:
        details = [row['layers'][name] for row in rows]
        by_issue = Counter(issue for _, issue in unique_gap_keys[name]['possible_hold_missing_mark'])
        evidence['counts_by_layers'][name] = {
            **{key: sum(item[key] for item in details) for key in completeness},
            'unique_missing_keys': {key: len(missing) for key, missing in sorted(unique_gap_keys[name].items())},
            'most_common_blockers_on_potential_holds': sorted(by_issue.items(), key=lambda x: (-x[1], x[0]))[:10],
        }
    selected = [*native_inputs, repo / S02 / 'admissions.parquet', repo / DAILY / 'development_signal_windows.parquet',
                repo / DAILY / 'development_warmup_closes.parquet', Path(continuity.MARKS), Path(continuity.EVENTS),
                Path(continuity.EXECUTIONS), repo / CON / 'cash_overlay.csv']
    selected.extend(additional_terms)
    if rejected_cash_flags:
        selected.extend(rejected_cash_flags)
        evidence['rejected_unresolved_cash_flags'] = rejected_count
    selected.extend(valuation_paths)
    selected.extend(split_paths)
    if identity_paths:
        selected.extend(identity_paths)
        evidence['identity_transfers'] = diagnostics
    if include_missing_hold_marks:
        evidence['missing_hold_marks'] = [(str(day), issue) for day, issue in
                                          sorted(unique_gap_keys['continuity_and_cash']['possible_hold_missing_mark'])]
    if include_missing_trade_states:
        evidence['missing_off_roster_trade_states'] = [
            (str(day), issue) for day, issue in sorted(unique_gap_keys['continuity_and_cash']['off_roster_missing_trade_state'])
        ]
    if include_all_gap_keys:
        evidence['all_gap_keys'] = {
            layer: {kind: [(str(day), issue) for day, issue in sorted(keys)]
                    for kind, keys in sorted(gaps.items())}
            for layer, gaps in unique_gap_keys.items()
        }
    return {'study': protocol['id'], **evidence, 'roster_inputs': widths,
            'continuity_counts_full_release': continuity_counts, 'cash_counts_full_release': extras,
            'source_sha256': {f.relative_to(repo).as_posix(): digest(f) for f in selected}, 'windows': rows}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--out', type=Path, default=HERE / 'result.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    protocol = json.loads((HERE / 'protocol.json').read_text())
    result = run(args.repo.resolve(), protocol)
    payload = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    if args.check:
        assert args.out.read_bytes() == payload
    else:
        args.out.write_bytes(payload)
    print(json.dumps({k: result[k] for k in ('origin_windows', 'maximum_disjoint_return_windows', 'session_overlap',
                                            'counts_by_layers')}, indent=2))


if __name__ == '__main__':
    main()
