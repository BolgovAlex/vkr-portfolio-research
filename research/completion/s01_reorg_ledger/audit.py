"""Проводки четырех реальных слияний при условии владения 100 старыми акциями."""

from argparse import ArgumentParser
from datetime import date, datetime, time, timedelta
from decimal import Decimal as D, ROUND_CEILING
from hashlib import sha256
import json
from pathlib import Path

from integration import corporate_events_i1 as ledger


HERE = Path(__file__).resolve().parent


def read_verified(folder, path, signature):
    data = (folder / path).read_bytes()
    if sha256(data).hexdigest() != signature:
        raise ValueError(f'Вход отличается от исходной ревизии: {path}')
    return json.loads(data)


def evidence(when, source):
    return ledger.Evidence(ledger.EvidenceStatus.VERIFIED, source, when)


def row(book, predecessor, successor, checkpoint):
    state, value = book.state, book.valuation(allow_incomplete=True)
    claims = {key.rsplit(':', 1)[-1]: {'amount_usd': str(claim.amount) if claim.amount is not None else None,
                                       'underlying_qty': str(claim.underlying_quantity),
                                       'payable_date': str(claim.pay_date) if claim.pay_date is not None else None}
              for key, claim in state.receivables.items()}
    return {
        'checkpoint': str(checkpoint),
        'predecessor_retired': predecessor in state.retired_instruments,
        'spendable_cash_posted_usd': str(state.cash),
        'whole_successor_shares': int(state.positions.get(successor, 0)),
        'sellable_successor_shares_posted': int(state.sellable.get(successor, 0)),
        'receivables': claims,
        'nav_usd': str(value.total) if value.total is not None else None,
        'known_nav_subtotal_usd': str(value.known_subtotal),
        'unknown_components': list(value.unknown_components),
    }


def replay_event(event, old_witness, depositary, verified_at, publication):
    start = date.fromisoformat(event['effective'])
    book_date = date.fromisoformat(event['completion_published'])
    end = date.fromisoformat(old_witness['end'])
    predecessor, successor = event['security_id'], event['successor_security_id']
    assert predecessor == old_witness['security_id']
    accepted = datetime.fromisoformat(publication['accepted'])
    assert start <= accepted.date() == book_date <= end and accepted.time() < time(16)

    instruments = [ledger.Instrument(predecessor, event['ticker'])]
    if successor:
        instruments.append(ledger.Instrument(successor, event['successor']))
    initial = ledger.Moment(start - timedelta(days=1), ledger.Phase.CLOSE)
    qty = old_witness['original_shares_example']
    book = ledger.Ledger(instruments, cash=0, positions={predecessor: qty},
                         as_of=initial, data_mode=ledger.DataMode.HISTORICAL)
    merger = ledger.Moment(book_date, ledger.Phase.CLOSE)
    identity = f"merger:{event['ticker']}"
    book.apply(ledger.MandatoryMerger(
        event_id=identity, when=merger,
        evidence=evidence(merger, publication['source']),
        effective_date=start, predecessor_id=predecessor, successor_id=successor,
        successor_ratio=D(event['successor_ratio']), cash_per_old_share=D(event['fixed_cash_per_share_usd']),
    ))
    effective_row = row(book, predecessor, successor, book_date)

    for field in ('announced_cash_payment_date', 'announced_stock_payment_date',
                  'reported_cash_processing_date', 'reported_cash_value_date'):
        if depositary.get(field) is not None:
            assert start <= date.fromisoformat(depositary[field]) <= end
    if depositary:
        assert depositary['issuer_effective_date'] == str(start)
        assert depositary['isin'][2:-1] == predecessor.split('.', 1)[1]
        assert depositary['customer_cash_credit_date'] is None
        assert depositary['customer_stock_release_date'] is None

    price = old_witness['end_successor_cta_usd']
    if successor and price is not None:
        closed = ledger.Moment(end, ledger.Phase.CLOSE)
        source = evidence(closed, 'Первичная дневная отметка CTA из S01 monthly paths')
        book.apply(ledger.SetMark(
            event_id=identity + ':closing_mark', when=closed, evidence=source,
            instrument_id=successor,
            price=ledger.Price(D(str(price)), ledger.PriceBasis.NOMINAL, source, observed_at=closed),
        ))
    end_row = row(book, predecessor, successor, end)
    assert end_row['whole_successor_shares'] == old_witness['whole_successor_shares_due']
    assert D(end_row['receivables'].get('cash', {}).get('amount_usd', '0')) == D(old_witness['gross_fixed_cash_due_usd'])
    assert end_row['spendable_cash_posted_usd'] == '0' and end_row['sellable_successor_shares_posted'] == 0
    assert all(item['payable_date'] is None for item in end_row['receivables'].values())

    public_fraction = None
    if event['fractional_cash_price_usd'] is not None:
        item = book.state.receivables[identity + ':cash_in_lieu']
        amount = (item.underlying_quantity * D(event['fractional_cash_price_usd'])).quantize(
            D('0.01'), rounding=ROUND_CEILING)
        when = ledger.Moment(verified_at, ledger.Phase.BEFORE_OPEN)
        book.apply(ledger.ConfirmClaim(
            event_id=identity + ':fraction_form', when=when,
            evidence=evidence(when, 'Публичная форма 8937, дата проверки исследователем'),
            claim_id=item.claim_id, amount=amount, pay_date=None,
        ))
        assert D(old_witness['gross_total_cash_due_usd']) == amount + D(old_witness['gross_fixed_cash_due_usd'])
        assert book.state.cash == 0 and book.state.receivables[item.claim_id].pay_date is None
        public_fraction = {'verified_at': str(verified_at), 'amount_usd': str(amount),
                           'payable_date': None, 'cash_posted_usd': str(book.state.cash)}

    return {
        'ticker': event['ticker'], 'initial_holding_shares_example': qty,
        'sec_filing_acceptance_et': publication,
        'terms_booked_at_close': effective_row,
        'end_successor_mark_usd': price,
        'window_end': end_row,
        'fraction_amount_verified_later': public_fraction,
        'depositary_notice': depositary or None,
    }


def audit(inputs):
    plan = json.loads((HERE / 'protocol.json').read_text())
    files = {name: read_verified(inputs, name, digest) for name, digest in plan['monthly_paths_sha256'].items()}
    events = files['corporate_events.json']
    old_audit = files['evidence.json']
    depositary = json.loads((HERE / 'depositary_evidence.json').read_text())
    current = date.fromisoformat(plan['public_document_verification_date'])
    witnesses = {w['security_id']: w for w in old_audit['corporate_event_witnesses']}
    outcomes = [replay_event(event, witnesses[event['security_id']],
                             depositary.get(event['ticker'], {}), current,
                             plan['completion_publications_et'][event['ticker']])
                for event in events]
    return {
        'base_revision': plan['base_revision'],
        'assumed_initial_cash_usd_per_case': 0,
        'strict_months_in_frozen_release': old_audit['strict_months_in_frozen_release'],
        'examples': outcomes,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = json.dumps(audit(args.inputs), ensure_ascii=False, indent=2) + '\n'
    artifact = HERE / 'evidence.json'
    if args.check:
        if artifact.read_text() != result:
            raise SystemExit('Проводки отличаются от зафиксированных')
    else:
        artifact.write_text(result)


if __name__ == '__main__':
    main()
