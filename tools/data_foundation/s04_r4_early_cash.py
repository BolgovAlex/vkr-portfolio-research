"""Repeat the eight early r4 stops with dated issuer cash terms."""

from collections import Counter
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_replay as replay
from tools.data_foundation import s04_r4_extended_exits as exits
from tools.data_foundation import s04_replay_r3 as r3
from tools.stage_close.s03 import file_info, load_json, save_json


OUT = exits.r4.OUT / 'early_cash'
PROTOCOL = OUT / 'protocol.json'
SOURCES = OUT / 'receipts.json'
TERMS = OUT / 'terms.csv'


def check_claim(actions, stop, terms):
    day = date.fromisoformat(stop['day'])
    payable = date.fromisoformat(terms.pay_date)
    key = terms.security_id
    quantity = Decimal(stop['state_at_stop']['positions'][key])
    amount = quantity * Decimal(terms.amount_usd)
    ledger = replay.ledger
    book = ledger.Ledger([ledger.Instrument(key, key)], cash='100', positions={key: quantity})
    payments = {}
    audit = {}
    assert replay.post_events(book, day, actions[day], payments, {key: quantity}, audit) is None
    claim = f'{key}:{day}'
    assert audit == {claim: amount} and payments == {claim: payable}
    assert book.state.cash == 100 and book.state.receivables[claim].amount == amount
    timestamp = ledger.Moment(payable, ledger.Phase.PAYMENT)
    evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, terms.source_url, timestamp)
    book.apply(ledger.PayClaim(event_id=f'pay:{claim}', when=timestamp, evidence=evidence, claim_id=claim))
    assert book.state.cash == 100 + amount and not book.state.receivables
    return {'security_id': key, 'shares': str(quantity), 'claim_usd': str(amount),
            'payable_date': str(payable)}


def main():
    plan = load_json(replay.PROTOCOL)
    archive = load_json(exits.BASELINE)
    inputs = exits.load_r4_inputs()
    _, actions, _, clocks, *_ = inputs
    sessions = list(clocks)
    assert sessions == sorted(sessions)
    terms = {(row.date, row.security_id): row for row in pd.read_csv(TERMS, dtype=str).itertuples(index=False)}
    receipts = load_json(SOURCES)
    assert set(terms) == {(row['ex_date'], row['security_id']) for row in receipts['sources']}
    for source in receipts['sources']:
        row = terms[source['ex_date'], source['security_id']]
        assert tuple(source[field] for field in ('source_url', 'amount_usd', 'record_date', 'pay_date',
                                                  'publication_date')) == (
            row.source_url, row.amount_usd, row.record_date, row.pay_date, row.publication_date)
    for (day, key), row in terms.items():
        record = date.fromisoformat(row.record_date)
        assert row.publication_date < day < row.record_date < row.pay_date <= plan['development_end']
        assert date.fromisoformat(row.pay_date) in clocks
        if row.symbol != 'PM':
            assert sessions[sessions.index(record) - 2].isoformat() == day
        item = actions[date.fromisoformat(day)][key]
        assert item.source_symbol == row.symbol and not item.basis_failure and item.cash_failure
        assert item.event_type == 'dividends' and item.split_ratio == 1

    original = [row for row in archive['runs'] if row['unknown']
                and (row['unknown']['day'], row['unknown']['key']) in terms]
    assert len(original) == 8
    assert all(row['unknown']['reason'] == 'unresolved_cash_amount_or_payment' for row in original)
    with localcontext() as context:
        context.prec = 40

        def run(row):
            return replay.replay(plan, inputs, start=date.fromisoformat(row['start']),
                                 policy=row['policy'], bps=row['cost_bps'])

        earlier = [run(row) for row in original]
        assert [row[0] for row in earlier] == original
        assert r3.apply_cash(actions, TERMS) == {'added': len(terms)}
        pairs = []
        for (baseline, old_orders, old_fills, old_days) in earlier:
            stop = baseline['unknown']
            day = date.fromisoformat(stop['day'])
            updated, orders, fills, days = run(baseline)
            for old, new in ((old_orders, orders), (old_fills, fills), (old_days, days)):
                assert old == [entry for entry in new if entry[0] < day]
            residual = updated['unknown']
            assert not residual or residual['day'] >= str(day)
            claims = [check_claim(actions, stop, terms[stop['day'], key])
                      for key in stop['pending_unknown_events']]
            if residual and residual['day'] == str(day):
                assert residual['key'] not in stop['pending_unknown_events'] or not residual.get(
                    'pending_unknown_events')
            pairs.append({'baseline': baseline, 'issuer_cash': updated, 'claim_checks': claims})
            print(baseline['start'], baseline['policy'], baseline['cost_bps'], stop['day'],
                  'through', updated['last_completed_session'], flush=True)
    remaining_stops = Counter(pair['issuer_cash']['unknown']['reason'] for pair in pairs
                              if pair['issuer_cash']['unknown'])
    save_json(OUT / 'replay.json', {
        'protocol': load_json(PROTOCOL)['id'], 'ordinary_cash_terms': len(terms),
        'paired_controls': pairs, 'remaining_stops': dict(remaining_stops),
        'strict_auction_execution_certified': False, 'reserved_outcomes_read': False,
        'inputs': [file_info(path) for path in (PROTOCOL, SOURCES, TERMS, exits.BASELINE, exits.r4.BASELINE,
                                               replay.PROTOCOL, exits.aph.OVERLAY, exits.aon.SOURCE)],
        'code': [file_info(Path(path)) for path in (__file__, exits.__file__, exits.r4.__file__,
                                                    r3.__file__, replay.__file__)],
    })


if __name__ == '__main__':
    main()
