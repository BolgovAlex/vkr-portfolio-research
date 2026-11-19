"""Replay the six remaining early r4 cash stops using matched BLK and APD issuer terms."""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_replay as replay
from tools.data_foundation import s04_r4_early_cash as early
from tools.data_foundation import s04_r4_extended_exits as exits
from tools.data_foundation import s04_replay_r3 as r3
from tools.stage_close.s03 import file_info, load_json, save_json


OUT = exits.r4.OUT / 'cash_series'
PROTOCOL = OUT / 'protocol.json'
ISSUER = OUT / 'issuer_rows.csv'
TERMS = OUT / 'terms.csv'
ALTRIA = OUT / 'altria_terms.csv'
AGILENT = OUT / 'agilent_terms.csv'
BASELINE = early.OUT / 'replay.json'
BLK = 'CUSIP.09247X101'
APD = 'CUSIP.009158106'
ORIGINAL_STOPS = {
    ('2014-08-28', BLK), ('2015-06-29', APD), ('2016-06-29', APD),
}
UNRESOLVED = 'unresolved_cash_amount_or_payment'
FIRST_CONTROL = date(2014, 3, 31)
NO_SETTLEMENT = {date(2016, 10, 10)}


def reconcile(inputs, plan):
    _, actions, _, clocks, *_ = inputs
    sessions = list(clocks)
    assert sessions == sorted(sessions)
    settlement_sessions = [day for day in sessions if day not in NO_SETTLEMENT]
    rows = pd.read_csv(ISSUER, dtype=str, keep_default_na=False)
    assert rows.groupby(['symbol', 'security_id']).size().to_dict() == {('BLK', BLK): 32, ('APD', APD): 32}
    concordance = []
    for row in rows.itertuples(index=False):
        day = date.fromisoformat(row.ex_date_override or row.issuer_ex_date)
        record = date.fromisoformat(row.record_date)
        payable = date.fromisoformat(row.pay_date)
        known = date.fromisoformat(row.publication_date)
        key = row.security_id
        nominal = Decimal(row.nominal_override_usd or row.issuer_amount_usd)
        assert nominal > 0 and nominal == round(nominal, 2)
        assert known < day < record < payable and day in clocks
        if row.ex_date_override:
            assert date.fromisoformat(row.issuer_ex_date) not in clocks
            assert row.symbol == 'APD' and sessions[sessions.index(record) - 1] == day
        item = actions.get(day, {}).get(key)
        if item is None:
            status = 'no_path_event'
        else:
            assert item.source_symbol == row.symbol and item.event_type == 'dividends'
            assert item.split_ratio == 1 and not item.basis_failure
            if day < FIRST_CONTROL:
                status = 'before_first_control'
            elif payable > date.fromisoformat(plan['development_end']):
                assert item.event_status == 'payment_outside_development' and pd.isna(item.payable_on)
                status = 'outside_development'
            elif item.cash_failure:
                assert item.event_status == UNRESOLVED and payable in clocks
                delta = 2 if day < date(2017, 9, 5) else 1
                assert settlement_sessions[settlement_sessions.index(record) - delta] == day
                status = 'added'
            else:
                assert payable in clocks
                assert Decimal(str(item.cash_usd)) == nominal and item.payable_on.date() == payable
                status = 'already_agrees'
        concordance.append({
            'date': str(day), 'security_id': key, 'symbol': row.symbol,
            'pay_date': row.pay_date, 'amount_usd': format(nominal, '.2f'),
            'source_url': row.override_source_url or row.source_url,
            'evidence_grade': 'issuer_history_and_filing_or_release' if row.override_source_url else 'issuer_history',
            'record_date': row.record_date, 'publication_date': row.publication_date,
            'status': status,
        })
    by_key = {(date.fromisoformat(row['date']), row['security_id']) for row in concordance}
    assert len(by_key) == len(concordance)
    basis_events = []
    for day, items in actions.items():
        if not FIRST_CONTROL <= day <= date.fromisoformat(plan['development_end']):
            continue
        for key in items.keys() & {BLK, APD}:
            item = items[key]
            if item.event_type == 'dividends':
                assert (day, key) in by_key
            else:
                assert item.basis_failure and (day, key) not in by_key
                basis_events.append({'date': str(day), 'security_id': key, 'status': item.event_status})
    return concordance, basis_events


def validate_path(fills, daily, start, concordance):
    trades = defaultdict(Decimal)
    by_day = defaultdict(list)
    for day, key, units, _, _ in fills:
        by_day[day].append((key, units))
    relevant = defaultdict(list)
    for term in concordance:
        relevant[date.fromisoformat(term['date'])].append(term)
    end = daily[-1][0]
    assert daily[0][0] == start
    claims = []
    no_archive = []
    for day, _, _, _ in daily:
        for term in relevant[day]:
            units = trades[term['security_id']]
            if term['status'] == 'no_path_event':
                assert units == 0, term
                no_archive.append({'date': str(day), 'security_id': term['security_id']})
            elif units > 0 and term['status'] == 'added':
                claims.append({'security_id': term['security_id'], 'date': str(day),
                               'shares': str(units), 'claim_usd': str(units * Decimal(term['amount_usd'])),
                               'payable_date': term['pay_date'],
                               'payable_session_completed': date.fromisoformat(term['pay_date']) <= end})
        for key, units in by_day[day]:
            trades[key] += units
    return claims, no_archive


def compare_path(run, baseline_trace, term, actions, concordance):
    baseline, old_orders, old_fills, old_daily = baseline_trace
    stop = baseline['unknown']
    day = date.fromisoformat(stop['day'])
    start = date.fromisoformat(baseline['start'])
    assert (term.date, term.security_id) == (stop['day'], stop['key'])
    updated_trace = run(baseline)
    updated, orders, fills, daily = updated_trace
    for before, after in ((old_orders, orders), (old_fills, fills), (old_daily, daily)):
        assert before == [row for row in after if row[0] < day]
    assert date.fromisoformat(updated['last_completed_session']) >= day
    checked_claim = early.check_claim(actions, stop, term)
    claims, no_archive = validate_path(fills, daily, start, concordance)
    assert any(claim['date'] == stop['day'] and
               all(claim[field] == value for field, value in checked_claim.items()) for claim in claims)
    print(start, baseline['policy'], baseline['cost_bps'], stop['day'], 'through',
          updated['last_completed_session'], updated['unknown'] and (
              updated['unknown']['day'], updated['unknown']['key'], updated['unknown']['reason']), flush=True)
    return updated_trace, {
        'baseline': baseline, 'updated': updated,
        'unchanged_prefix': {'orders': len(old_orders), 'fills': len(old_fills), 'daily_marks': len(old_daily)},
        'entitlements': claims, 'issuer_only_dates_with_zero_position': no_archive,
    }


def run_followup(run, baselines, actions, clocks, concordance, path, expected, protocol):
    frame = pd.read_csv(path, dtype=str)
    term, = frame.itertuples(index=False)
    assert (term.date, term.security_id, term.symbol) == expected
    day = date.fromisoformat(term.date)
    record = date.fromisoformat(term.record_date)
    assert term.publication_date < term.date < term.record_date < term.pay_date
    sessions = list(clocks)
    assert sessions[sessions.index(record) - 2] == day
    assert date.fromisoformat(term.pay_date) in clocks
    item = actions[day][term.security_id]
    assert item.source_symbol == term.symbol and item.event_type == 'dividends'
    assert item.cash_failure and not item.basis_failure and item.split_ratio == 1
    assert item.event_status == UNRESOLVED
    stop_keys = {(trace[0]['unknown']['day'], trace[0]['unknown']['key'], trace[0]['unknown']['reason'])
                 for trace in baselines}
    assert len(baselines) == 2 and stop_keys == {(term.date, term.security_id, UNRESOLVED)}
    assert r3.apply_cash(actions, path) == {'added': 1}
    rows = [*concordance, {**term._asdict(), 'status': 'added'}]
    updated_traces, comparisons = zip(*(compare_path(run, trace, term, actions, rows) for trace in baselines))
    return rows, updated_traces, {'protocol': protocol['id'], 'term': term._asdict(),
                                  'paired_controls': comparisons}


def main():
    protocol = load_json(PROTOCOL)
    plan = load_json(replay.PROTOCOL)
    previous = load_json(BASELINE)['paired_controls']
    original = [pair['issuer_cash'] for pair in previous if pair['issuer_cash']['unknown']]
    assert len(original) == 6
    assert {(row['unknown']['day'], row['unknown']['key']) for row in original} == ORIGINAL_STOPS
    assert all(row['unknown']['reason'] == UNRESOLVED for row in original)

    inputs = exits.load_r4_inputs()
    actions = inputs[1]
    assert r3.apply_cash(actions, early.TERMS) == {'added': 5}
    concordance, basis_events = reconcile(inputs, plan)
    accepted = [{field: value for field, value in row.items() if field != 'status'}
                for row in concordance if row['status'] == 'added']
    terms = pd.read_csv(TERMS, dtype=str)
    assert terms.to_dict('records') == accepted
    assert len(accepted) == 9
    assert ORIGINAL_STOPS <= {(row['date'], row['security_id']) for row in accepted}
    term_rows = {(row.date, row.security_id): row for row in terms.itertuples(index=False)}
    pairs = []
    followup_baselines = []
    with localcontext() as context:
        context.prec = 40

        def run(row):
            return replay.replay(plan, inputs, start=date.fromisoformat(row['start']),
                                 policy=row['policy'], bps=row['cost_bps'])

        baselines = [run(row) for row in original]
        assert [row[0] for row in baselines] == original
        assert r3.apply_cash(actions, TERMS) == {'added': len(accepted)}
        for baseline_trace in baselines:
            baseline = baseline_trace[0]
            stop = baseline['unknown']
            term = term_rows[stop['day'], stop['key']]
            updated_trace, comparison = compare_path(run, baseline_trace, term, actions, concordance)
            comparison['issuer_cash_series'] = comparison.pop('updated')
            pairs.append(comparison)
            if date.fromisoformat(baseline['start']) == FIRST_CONTROL:
                followup_baselines.append(updated_trace)

        rows, traces, altria = run_followup(run, followup_baselines, actions, inputs[3], concordance,
                                           ALTRIA, ('2014-09-11', 'CUSIP.02209S103', 'MO'),
                                           protocol['altria_followup'])
        _, _, agilent = run_followup(run, traces, actions, inputs[3], rows,
                                    AGILENT, ('2014-09-26', 'CUSIP.00846U101', 'A'),
                                    protocol['agilent_followup'])

    save_json(OUT / 'replay.json', {
        'protocol': protocol['id'], 'reconciled_issuer_rows': len(concordance),
        'concordance_counts': dict(Counter(row['status'] for row in concordance)),
        'concordance': concordance, 'separate_basis_events': basis_events, 'paired_controls': pairs,
        'altria_followup': altria, 'agilent_followup': agilent,
        'strict_auction_execution_certified': False, 'reserved_outcomes_read': False,
        'inputs': [file_info(path) for path in [PROTOCOL, ISSUER, TERMS, ALTRIA, AGILENT, BASELINE, early.TERMS,
                                               exits.BASELINE, exits.r4.BASELINE, exits.aph.OVERLAY,
                                               exits.aon.SOURCE, *inputs[-1]]],
        'code': [file_info(Path(path)) for path in [__file__, early.__file__, exits.__file__,
                                                   exits.r4.__file__, r3.__file__, replay.__file__]],
    })


if __name__ == '__main__':
    main()
