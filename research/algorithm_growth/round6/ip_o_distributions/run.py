"""Fixed hypothetical lots, valuation only; not execution or a strategy backtest."""
from argparse import ArgumentParser
import csv
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path

from integration import corporate_events_i1 as ledger
from research.algorithm_growth.round6.cnc_frt_terms import run as previous
from research.algorithm_growth.round6.nvent_year import run as nvent

HERE = Path(__file__).resolve().parent
END = date(2021, 12, 31)
PAIRS = {
    'IP': {'parent': 'CUSIP.460146103', 'child': 'CUSIP.871332102', 'child_symbol': 'SLVM', 'qty': 11,
           'ex': '2021-10-01', 'record': '2021-09-15', 'distribution': '2021-10-01',
           'source': 'https://infomemo.theocc.com/infomemos?number=49326',
           'issuer': 'https://www.sec.gov/Archives/edgar/data/51434/000005143422000016/ip-20211231.htm'},
    'O': {'parent': 'CUSIP.756109104', 'child': 'CUSIP.68629Y103', 'child_symbol': 'ONL', 'qty': 10,
          'ex': '2021-11-15', 'record': '2021-11-02', 'distribution': '2021-11-12',
          'source': 'https://infomemo.theocc.com/infomemos?number=49557',
          'issuer': 'https://www.sec.gov/Archives/edgar/data/726728/000072672822000046/o-20211231.htm'},
}
FILES = [HERE / 'valuation_marks.csv', HERE / 'terms.csv', HERE / 'cta_extract.json']


def inputs():
    marks = {}
    cta = json.loads(FILES[2].read_text())
    for r in nvent.rows(FILES[0]):
        key = date.fromisoformat(r['date']), r['security_id']
        assert key not in marks and r['scope'] == 'valuation_only' and r['execution_allowed'] == 'False'
        if r['basis'] == 'two_archives':
            assert Decimal(r['nominal_close_usd']) == Decimal(r['nasdaq_close_usd']) == Decimal(r['yahoo_close_usd'])
        elif r['basis'] == 'cta_and_nasdaq':
            match = [x for x in cta[key[0].strftime('%Y%m%d')]['rows'] if x['raw'].split(',')[3] == r['ticker']]
            assert len(match) == 1 and Decimal(r['nominal_close_usd']) == Decimal(r['nasdaq_close_usd']) == Decimal(match[0]['raw'].split(',')[7])
        else:
            assert r['basis'] == 'unknown' and not r['nominal_close_usd']
        marks[key] = r
    calendar = [date.fromisoformat(r['session_date']) for r in nvent.rows(nvent.SESSIONS)]
    for symbol, pair in PAIRS.items():
        expected = {d for d in calendar if date.fromisoformat(pair['ex']) <= d <= END}
        for key in (pair['parent'], pair['child']):
            assert {d for d, security in marks if security == key} == expected
    for day, extract in cta.items():
        for row in extract['rows']:
            fields = next(csv.reader([row['raw']]))
            assert fields[0] == 'ConsolidatedEODSummary' and fields[4:6] == ['Equity', 'NYSE']
            pair = next(p for sym, p in PAIRS.items() if fields[3] in (sym, p['child_symbol']))
            security = pair['parent'] if fields[3] in PAIRS else pair['child']
            d = date(int(day[:4]), int(day[4:6]), int(day[6:]))
            if d >= date.fromisoformat(pair['ex']) and marks[d, security]['nominal_close_usd']:
                assert Decimal(fields[7]) == Decimal(marks[d, security]['nominal_close_usd'])
    cta_days = {date(2021, 11, d) for d in (15, 16, 17, 18, 19, 22)}
    selected = {d for (d, key), row in marks.items() if key == PAIRS['O']['child'] and row['basis'] == 'cta_and_nasdaq'}
    assert selected == cta_days
    assert all(row['basis'] != 'unknown' for row in marks.values())
    return marks


def verify_raw(directory, marks):
    for symbol, pair in PAIRS.items():
        for ticker, security in ((symbol, pair['parent']), (pair['child_symbol'], pair['child'])):
            expected = {d: r for (d, key), r in marks.items() if key == security}
            for kind in ('nasdaq', 'yahoo'):
                shas = {r[f'{kind}_sha256'] for r in expected.values()}
                assert len(shas) == 1
                spec = {kind: {'sha256': shas.pop(), 'date_format': '%m/%d/%Y' if kind == 'nasdaq' else '%Y-%m-%d'}}
                raw = nvent.read_raw(kind, directory / f'{kind}_{ticker}.csv', spec, days=set(expected))
                for d, row in expected.items():
                    item = raw.get(d)
                    if not row[f'{kind}_line']:
                        assert item is None
                    else:
                        assert item == (int(row[f'{kind}_line']), Decimal(row[f'{kind}_close_usd']), int(row[f'{kind}_volume']))


def verify_cta(directory):
    for day, source in json.loads(FILES[2].read_text()).items():
        path = directory / f'CTA.Summary.EODSUM.{day}.csv'
        assert nvent.digest(path) == source['sha256']
        selected = {r['line']: r['raw'] for r in source['rows']}
        last = {}
        with path.open() as f:
            for number, line in enumerate(f, 1):
                line = line.rstrip('\r\n')
                if number == 2:
                    assert line == source['header']
                if number in selected:
                    assert line == selected[number]
                if line.startswith('ConsolidatedEODSummary,'):
                    fields = line.split(',')
                    if fields[4:6] == ['Equity', 'NYSE']:
                        last[fields[3]] = number
        assert line == source['footer'] == f'total {number-3}'
        assert all(last[r['raw'].split(',')[3]] == r['line'] for r in source['rows'])


def replay(symbol, pair, marks, extra=0):
    ex = date.fromisoformat(pair['ex'])
    parent, child, qty = pair['parent'], pair['child'], pair['qty'] + extra
    book = ledger.Ledger([ledger.Instrument(parent, symbol), ledger.Instrument(child, pair['child_symbol'])],
                         cash=0, positions={parent: qty}, as_of=ledger.Moment(ex-timedelta(days=1), ledger.Phase.CLOSE),
                         data_mode=ledger.DataMode.SYNTHETIC)
    moment = ledger.Moment(ex, ledger.Phase.BEFORE_OPEN)
    book.apply(ledger.SpinOff(event_id=symbol+'-distribution', when=moment,
        evidence=ledger.Evidence(ledger.EvidenceStatus.VERIFIED, pair['source'], moment), ex_date=ex,
        parent_id=parent, child_id=child, ratio=Fraction(1, pair['qty']), delivered=False,
        legal_distribution_date=date.fromisoformat(pair['distribution']), eligible_nominal_qty=Decimal(qty)))
    terms = [r for r in nvent.rows(FILES[1]) if r['security_id'] in (parent, child)]
    output = {}
    for day in sorted(d for d, key in marks if key == parent):
        for seq, row in enumerate(r for r in terms if r['date'] == str(day)):
            moment = ledger.Moment(day, ledger.Phase.BEFORE_OPEN, seq+1)
            claim = f"{row['security_id']}:{day}"
            book.apply(ledger.DividendEntitlement(event_id=claim, when=moment,
                evidence=ledger.Evidence(ledger.EvidenceStatus.VERIFIED, row['source_url'], moment),
                instrument_id=row['security_id'], claim_id=claim, ex_date=day,
                pay_date=date.fromisoformat(row['pay_date']), amount_per_nominal_share=Decimal(row['amount_usd'])))
        for seq, key in enumerate((parent, child)):
            quote = marks[day, key]['nominal_close_usd']
            if quote:
                moment = ledger.Moment(day, ledger.Phase.CLOSE, seq)
                mark = ledger.Price(Decimal(quote), ledger.PriceBasis.NOMINAL,
                    ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'valuation-only close', moment), observed_at=moment)
                book.apply(ledger.SetMark(event_id=f'{key}:{day}', when=moment, evidence=mark.evidence, instrument_id=key, price=mark))
        state = book.state
        assert state.positions == {parent: Decimal(qty), child: Decimal(1)}
        assert state.cash == 0 and state.sellable[child] == 0
        claims = sum((Decimal(r['amount_usd'])*qty for r in terms if r['security_id'] == parent and r['date'] <= str(day)), Decimal(0))
        assert sum(c.amount for c in state.receivables.values() if c.amount is not None) == claims
        fractions = [c for c in state.receivables.values() if c.kind == 'cash_in_lieu']
        if extra:
            assert len(fractions) == 1 and fractions[0].amount is None and book.valuation(allow_incomplete=True).total is None
            assert fractions[0].underlying_quantity == Fraction(1, pair['qty'])
        else:
            assert not fractions
        p, c = (marks[day, key]['nominal_close_usd'] for key in (parent, child))
        known = qty*Decimal(p) + claims
        if c:
            known += Decimal(c)
            valuation = book.valuation(allow_incomplete=True)
            assert valuation.known_subtotal == known
            if not extra:
                assert valuation.total == known
        # A previous close must never stand in for an unavailable current mark.
        complete = bool(c) and not extra
        output[str(day)] = {'parent_close': p, 'child_close': c or None,
            'parent_claims': str(claims), 'child_claims': '0',
            'economic_value_usd': str(known) if complete else None,
            'known_subtotal_usd': str(known), 'missing_child_mark': not bool(c),
            'cash_in_lieu_usd': None if extra else 'not_applicable',
            'fractional_child_qty': str(fractions[0].underlying_quantity) if extra else '0',
            'available_cash_usd': str(state.cash), 'child_sellable': str(state.sellable[child])}
    return output


def audit(marks):
    result = {}
    for symbol, pair in PAIRS.items():
        days = replay(symbol, pair, marks)
        fractional = replay(symbol, pair, marks, extra=1)
        protocol, sources = previous.coverage_inputs(include_new_rights=True)
        snapshot = previous.COVERAGE.run(previous.ROOT, protocol, observe_hold=(date.fromisoformat(pair['ex']), pair['parent']), **sources)
        gates = snapshot['counts_by_layers']['continuity_and_cash']
        assert snapshot['origin_windows'] == 46 and gates['conservative_inventory_support_complete'] == 0
        windows = []
        for w in snapshot['windows']:
            held = w['layers']['continuity_and_cash']['possible_hold_before_open']
            row = {'origin': w['origin'], 'terminal': w['terminal'], 'held_before_open': held}
            if held:
                terminal = min(w['terminal'], str(END))
                applicable = [d for d in days if d <= terminal]
                assert terminal in days
                row.update(observed_sessions=len(applicable), valued_sessions=sum(days[d]['economic_value_usd'] is not None for d in applicable),
                           missing_mark_sessions=sum(days[d]['missing_child_mark'] for d in applicable), last_value=days[terminal])
            windows.append(row)
        result[symbol] = {'terms': pair, 'origin_windows': len(windows),
            'eligible_windows': sum(w['held_before_open'] is True for w in windows),
            'eligible_window_session_valuations': sum(w.get('valued_sessions', 0) for w in windows),
            'windows': windows, 'daily_values': days, 'fractional_control_at_end': fractional[str(END)],
            'strict_entry_windows': gates['entry_support_complete'], 'strict_hold_windows': gates['conservative_inventory_support_complete'],
            'coverage_input_sha256': snapshot['source_sha256']}
    return {'source_sha256': {p.relative_to(previous.ROOT).as_posix(): nvent.digest(p) for p in FILES+[nvent.SESSIONS]},
            'pairs': result, 'mark_basis_counts': {basis: sum(r['basis'] == basis for r in marks.values()) for basis in ('two_archives','cta_and_nasdaq','unknown')},
            'assumes_no_broker_cash_credit': True, 'child_delivered': False, 'execution_keys_added': 0, 'strict_admission_changed': False}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path)
    parser.add_argument('--cta-dir', type=Path)
    args = parser.parse_args()
    marks = inputs()
    if args.raw_dir:
        verify_raw(args.raw_dir, marks)
    if args.cta_dir:
        verify_cta(args.cta_dir)
    payload = json.dumps(audit(marks), indent=2)+'\n'
    if args.check:
        assert (HERE/'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
