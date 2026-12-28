"""Replay the same S04 controls with additional rights and carried-position evidence."""

from collections import Counter
from datetime import date
from decimal import localcontext
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_paths as paths
from tools.data_foundation import s04_close_replay as previous
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s04/cash_continuity'
SPLITS = OUT / 'split_terms.csv'
CASES = OUT / 'cases/cash_terms_round2.csv'
ISSUER = OUT / 'issuer/dividend_terms.csv'
PREVIOUS_ISSUER = previous.OUT / 'dividend_terms.csv'
EXECUTIONS = OUT / 'exits/exit_execution.csv'
MARKS = OUT / 'exits/continuation_marks.csv'
EVENTS = OUT / 'exits/continuation_events.csv'
KEY = ['date', 'security_id']
CUTOFF = pd.Timestamp('2021-12-31')


def register_events(actions, events):
    for row in events.fillna({'event_evidence': ''}).itertuples(index=False):
        actions.setdefault(row.date.date(), {})[row.security_id] = row


def extend_positions(marks, actions, tape, halts, day_trade):
    extensions = pd.read_csv(MARKS, parse_dates=['date', 'signal_date']).set_index(KEY, verify_integrity=True)
    assert extensions.index.intersection(marks.index).empty
    assert extensions.index.get_level_values('date').max() <= CUTOFF
    clocks = pd.read_parquet(paths.MARKS, columns=[*paths.KEY, 'signal_at_utc'])
    dated = extensions.reset_index().merge(clocks, on=paths.KEY, validate='many_to_one')
    assert len(dated) == len(extensions)
    assert pd.to_datetime(dated.latest_anchor_published_at_utc, utc=True).le(
        pd.to_datetime(dated.signal_at_utc, utc=True)).all()
    marks = pd.concat([marks, extensions[marks.columns]]).sort_index()
    events = pd.read_csv(EVENTS, parse_dates=['date', 'payable_on'])
    assert not events.duplicated(KEY).any()
    assert pd.MultiIndex.from_frame(events[KEY]).difference(extensions.index).empty
    register_events(actions, events)
    executions = pd.read_csv(EXECUTIONS, parse_dates=['date'])
    assert not executions.duplicated(KEY).any() and executions.date.le(CUTOFF).all()
    supported = executions.loc[executions.sell_reference_supported & executions.positive_regular_session_volume]
    extra_keys = {(row.date.date(), row.security_id) for row in supported.itertuples(index=False)}
    assert day_trade.isdisjoint(extra_keys)
    day_trade.update(extra_keys)
    for row in supported.itertuples(index=False):
        price = row.cta_consolidated_close_usd
        if pd.notna(price):
            tape[(row.date.date(), row.security_id)] = price
    halts.update((row.date.date(), row.security_id) for row in executions.loc[executions.blocks_close].itertuples(index=False))
    return marks, {'exit_only_session_evidence': len(extra_keys), 'carried_daily_rows': len(extensions),
                   'fresh_carried_marks': int(extensions.nominal_close_candidate_usd.notna().sum()),
                   'carried_event_rows': len(events)}


def restore_splits(marks, actions):
    signals, bars, events, calendar, special, identity, terms, cutoff = paths.sources()
    split_terms = pd.read_csv(SPLITS, dtype=str, keep_default_na=False)
    split_terms['date'] = pd.to_datetime(split_terms.event_date)
    assert split_terms.announced_date.lt(split_terms.event_date).all()
    assert split_terms.pay_date.lt(split_terms.event_date).all()
    permitted = signals.loc[signals.source_symbol.isin(split_terms.source_symbol)]
    plan = paths.planned_paths(permitted, calendar)
    paths_to_check = plan.merge(split_terms[['source_symbol', 'date']], on='source_symbol', validate='many_to_one')
    affected = paths_to_check.loc[paths_to_check.date.ge(paths_to_check.entry) & paths_to_check.date.le(paths_to_check.end), paths.KEY]
    selected = plan.merge(affected, on=paths.KEY, validate='one_to_one')
    restored = paths.mark_paths(selected, bars, events, calendar, special, identity,
                                pd.concat([terms, split_terms], ignore_index=True), cutoff)
    nominal = 'nominal_close_candidate_usd'
    restored = restored.set_index(KEY).join(marks[['signal_date', nominal]].rename(
        columns={'signal_date': 'baseline_anchor', nominal: 'baseline_close'}))
    retained = restored.loc[restored.signal_date.eq(restored.baseline_anchor)]
    new_marks = retained.loc[retained[nominal].notna() & retained.baseline_close.isna()]
    assert new_marks.index.is_unique
    assert retained.loc[retained.baseline_close.notna(), nominal].eq(
        retained.loc[retained.baseline_close.notna(), 'baseline_close']).all()
    marks.loc[new_marks.index, [nominal, 'quote_status', 'share_factor_from_anchor', 'cash_failure', 'basis_failure']] = (
        new_marks[[nominal, 'quote_status', 'share_factor_from_anchor', 'cash_failure', 'basis_failure']])
    event_rows = retained.loc[retained.event_status.ne('no_recorded_event')].reset_index()
    event_rows = event_rows.loc[event_rows.apply(
        lambda x: x.split_ratio != 1 or (x.cash_usd > 0 and x.date.date() in actions
                                        and x.security_id in actions[x.date.date()]
                                        and actions[x.date.date()][x.security_id].cash_failure), axis=1)]
    new_splits = event_rows.loc[event_rows.split_ratio.ne(1)]
    assert set(new_splits.source_symbol) == set(split_terms.source_symbol)
    register_events(actions, event_rows[KEY + ['source_symbol', 'cash_failure', 'basis_failure', 'event_type',
                    'event_status', 'cash_usd', 'split_ratio', 'payable_on', 'event_evidence', 'cash_source_grade']])
    return {'confirmed_same_issue_splits': len(new_splits), 'fresh_nominal_days_restored': len(new_marks)}


def restore_cash(actions, issuer_file):
    cash = pd.read_csv(CASES, dtype={'amount_or_ratio': str}).rename(columns={'amount_or_ratio': 'cash_nominal'})
    cash['evidence_grade'] = cash.ex_date_basis
    bulk = pd.read_csv(issuer_file, dtype={'amount_usd': str}).rename(
        columns={'symbol': 'source_symbol', 'amount_usd': 'cash_nominal'})
    prior = pd.read_csv(PREVIOUS_ISSUER, dtype={'amount_or_ratio': str}).rename(
        columns={'amount_or_ratio': 'cash_nominal'})
    prior = prior.loc[prior.source_symbol.isin(['T', 'MRK'])]
    prior = prior.assign(evidence_grade=prior.source_symbol.map(
        {'T': 'issuer_nominal_and_rule_implied_ex_date', 'MRK': 'issuer_explicit_ex_date'}))
    expected = ['source_symbol', 'event_date', 'record_date', 'pay_date', 'cash_nominal', 'source_url', 'evidence_grade']
    terms = pd.concat([cash[[*expected, 'security_id']], bulk[expected], prior[expected]], ignore_index=True)
    terms['event_date'] = pd.to_datetime(terms.event_date)
    terms['record_date'] = pd.to_datetime(terms.record_date)
    terms['pay_date'] = pd.to_datetime(terms.pay_date)
    terms['cash_nominal'] = pd.to_numeric(terms.cash_nominal)
    assert terms.source_url.str.startswith('https://').all() and terms.cash_nominal.gt(0).all()
    restores = []
    disagreements = []
    unique_checks = ['source_symbol', 'event_date']
    for (symbol, ex_date), group in terms.groupby(unique_checks):
        row = group.iloc[0]
        uncertain = (group[['cash_nominal', 'pay_date', 'record_date']].drop_duplicates().shape[0] != 1
                     or not ex_date <= row.record_date <= row.pay_date <= CUTOFF)
        if uncertain:
            disagreements.append((symbol, str(ex_date.date())))
            continue
        catalog = actions.get(ex_date.date(), {})
        matches = [event for event in catalog.values() if event.source_symbol == symbol]
        if len(matches) != 1:
            continue
        event = matches[0]
        identified = group.security_id.dropna()
        if not identified.empty and not identified.eq(event.security_id).all():
            disagreements.append((symbol, str(ex_date.date())))
            continue
        if (event.basis_failure or not event.cash_failure or event.event_type != 'dividends'
                or event.event_status != 'unresolved_cash_amount_or_payment'):
            continue
        catalog[event.security_id] = event._replace(event_status='confirmed_nominal_cash_from_issuer',
            payable_on=row.pay_date, cash_usd=row.cash_nominal, event_evidence=row.source_url,
            cash_source_grade=row.evidence_grade, cash_failure=False)
        restores.append({'date': ex_date, 'security_id': event.security_id, 'symbol': symbol,
                         'pay_date': row.pay_date, 'amount_usd': row.cash_nominal, 'source_url': row.source_url,
                         'evidence_grade': row.evidence_grade})
    pd.DataFrame(restores).to_csv(OUT / 'cash_overlay.csv', index=False)
    return {'restored_cash_events': len(restores), 'term_conflicts_or_censored': disagreements,
            'by_symbol': dict(Counter(row['symbol'] for row in restores))}


def main():
    plan = load_json(previous.PROTOCOL)
    marks, actions, decisions, clocks, releases, tape, halts, day_trade, universe, original = previous.load_inputs(False)
    marks, exits = extend_positions(marks, actions, tape, halts, day_trade)
    facts = {**exits, **restore_splits(marks, actions), **restore_cash(actions, ISSUER)}
    inputs = (marks, actions, decisions, clocks, releases, tape, halts, day_trade, universe, original)
    baseline = load_json(previous.OUT / 'replay.json')
    kept = [row for row in baseline['runs'] if not row['cta_sensitivity']]
    rows = []
    with localcontext() as context:
        context.prec = 40
        for prior in kept:
            kwargs = {'start': date.fromisoformat(prior['start']), 'policy': prior['policy'], 'bps': prior['cost_bps']}
            result, orders, fills, daily = previous.replay(plan, inputs, **kwargs)
            rows.append(result)
            if prior['start'] == plan['first_signal'] and prior['cost_bps'] == plan['fee_bps'][0]:
                assert fills
                changed_day, key = fills[0][:2]
                _, mutated, new_fills, new_daily = previous.replay(plan, inputs, **kwargs, mutation=(changed_day,key))
                assert [item for item in orders if item[0] < changed_day] == [item for item in mutated if item[0] < changed_day]
                assert [item for item in daily if item[0] < changed_day] == [item for item in new_daily if item[0] < changed_day]
                assert fills[0] not in new_fills
                with_tape, *_ = previous.replay(plan, inputs, **kwargs, use_cta=True)
                rows.append(with_tape)
    common = []
    for prior in baseline['common_prefixes']:
        comparable = [row for row in rows if row['start'] == prior['start'] and not row['cta_sensitivity']]
        common.append({**prior, 'r2_last_good_session': min(row['last_completed_session'] for row in comparable),
                       'r2_common_daily_marks': min(row['daily_marks'] for row in comparable)})
    evidence = (*original, OUT / 'protocol.json', SPLITS, CASES, ISSUER, PREVIOUS_ISSUER, EXECUTIONS, MARKS, EVENTS,
                previous.OUT / 'replay.json', Path(paths.__file__), Path(previous.__file__))
    result = {'status': 'conditional_replay', 'observed_sources': facts, 'comparisons': common, 'runs': rows,
              'completed_full_runs': sum(row['unknown'] is None for row in rows),
              'strict_auction_execution_certified': False, 'reserved_outcomes_read': False,
              'prior_order_invariance_passed': True, 'inputs': [file_info(path) for path in evidence],
              'code': file_info(Path(__file__))}
    save_json(OUT / 'replay.json', result)
    print(facts)
    print(pd.DataFrame(common).to_string(index=False))


if __name__ == '__main__':
    main()
