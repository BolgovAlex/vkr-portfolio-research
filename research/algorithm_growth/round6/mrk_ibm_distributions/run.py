"""Conditional retained-lot valuation, not execution or an annual strategy backtest."""
from argparse import ArgumentParser
import csv
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path

from integration import corporate_events_i1 as ledger
from research.algorithm_growth.round6.cnc_frt_terms import run as previous
from research.algorithm_growth.round6.nvent_year import run as nvent
from tools.data_foundation import s04_close_replay as native
from tools.data_foundation import s04_replay_continuity as continuity

HERE = Path(__file__).resolve().parent
ROOT = previous.ROOT
END = date(2021, 12, 31)
PAIRS = {
    'MRK': {'parent': 'CUSIP.58933Y105', 'child': 'CUSIP.68622V106', 'child_symbol': 'OGN',
            'qty': 10, 'ex': '2021-06-03', 'distribution': '2021-06-02', 'record': '2021-05-17',
            'source': 'https://boxoptions.com/assets/BOXOnnMemo205070.pdf',
            'issuer': 'https://www.sec.gov/Archives/edgar/data/310158/000119312521180657/d190548d8k.htm'},
    'IBM': {'parent': 'CUSIP.459200101', 'child': 'CUSIP.50155Q100', 'child_symbol': 'KD',
            'qty': 5, 'ex': '2021-11-04', 'distribution': '2021-11-03', 'record': '2021-10-25',
            'source': 'https://infomemo.theocc.com/infomemos?number=49416',
            'issuer': 'https://www.sec.gov/Archives/edgar/data/51143/000155837021014643/ibm-20211103x8k.htm'},
}
TERMS = HERE / 'terms.csv'
FILES = [TERMS, HERE / 'parent_valuation_marks.csv', HERE / 'child_valuation_marks.csv', HERE / 'cta_extract.json']


def quotes():
    result = {}
    for path in FILES[1:3]:
        for row in nvent.rows(path):
            key = date.fromisoformat(row['date']), row['security_id']
            assert key not in result and row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
            assert Decimal(row['nominal_close_usd']) == Decimal(row['nasdaq_close_usd']) == Decimal(row['yahoo_close_usd'])
            result[key] = row
    calendar = [date.fromisoformat(r['session_date']) for r in nvent.rows(nvent.SESSIONS)]
    for symbol, pair in PAIRS.items():
        expected = {d for d in calendar if date.fromisoformat(pair['ex']) <= d <= END}
        for key in (pair['parent'], pair['child']):
            assert {d for d, security in result if security == key} == expected
    extracts = json.loads(FILES[3].read_text())
    for day, item in extracts.items():
        for row in item['rows']:
            fields = next(csv.reader([row['raw']]))
            assert fields[0] == 'ConsolidatedEODSummary' and fields[4:6] == ['Equity', 'NYSE']
            pair = next(p for symbol, p in PAIRS.items() if fields[3] in (symbol, p['child_symbol']))
            instrument = pair['parent'] if fields[3] in PAIRS else pair['child']
            d = date(int(day[:4]), int(day[4:6]), int(day[6:]))
            if d >= date.fromisoformat(pair['ex']):
                assert Decimal(fields[7]) == Decimal(result[d, instrument]['nominal_close_usd'])
    return result


def verify_raw(directory, values):
    for symbol, pair in PAIRS.items():
        for ticker, security in ((symbol, pair['parent']), (pair['child_symbol'], pair['child'])):
            expected = {day: row for (day, key), row in values.items() if key == security}
            for kind in ('nasdaq', 'yahoo'):
                sha = {row[f'{kind}_sha256'] for row in expected.values()}
                assert len(sha) == 1
                spec = {kind: {'sha256': sha.pop(), 'date_format': '%m/%d/%Y' if kind == 'nasdaq' else '%Y-%m-%d'}}
                raw = nvent.read_raw(kind, directory / f'{kind}_{ticker}.csv', spec)
                for day, row in expected.items():
                    line, price, volume = raw[day]
                    assert (line, price, volume) == (int(row[f'{kind}_line']), Decimal(row[f'{kind}_close_usd']), int(row[f'{kind}_volume']))


def verify_cta(directory):
    for day, source in json.loads(FILES[3].read_text()).items():
        path = directory / f'CTA.Summary.EODSUM.{day}.csv'
        assert previous.COVERAGE.digest(path) == source['sha256']
        selected = {row['line']: row['raw'] for row in source['rows']}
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
        assert line == source['footer'] == f'total {number - 3}'
        assert all(last[row['raw'].split(',')[3]] == row['line'] for row in source['rows'])


def replay(symbol, pair, values, extra=0):
    ex = date.fromisoformat(pair['ex'])
    parent, child, qty = pair['parent'], pair['child'], pair['qty'] + extra
    start = ledger.Moment(ex - timedelta(days=1), ledger.Phase.CLOSE)
    book = ledger.Ledger([ledger.Instrument(parent, symbol), ledger.Instrument(child, pair['child_symbol'])],
                         cash=0, positions={parent: qty}, as_of=start, data_mode=ledger.DataMode.SYNTHETIC)
    moment = ledger.Moment(ex, ledger.Phase.BEFORE_OPEN)
    book.apply(ledger.SpinOff(event_id=symbol + '-distribution', when=moment,
        evidence=ledger.Evidence(ledger.EvidenceStatus.VERIFIED, pair['source'], moment), ex_date=ex,
        parent_id=parent, child_id=child, ratio=Decimal(1)/Decimal(pair['qty']), delivered=False,
        legal_distribution_date=date.fromisoformat(pair['distribution']), eligible_nominal_qty=Decimal(qty)))
    output = {}
    terms = [r for r in nvent.rows(TERMS) if r['security_id'] in (parent, child)]
    days = sorted(day for day, key in values if key == parent)
    assert len(days) == (148 if symbol == 'MRK' else 40)
    for day in days:
        for sequence, row in enumerate(r for r in terms if r['date'] == str(day)):
            moment = ledger.Moment(day, ledger.Phase.BEFORE_OPEN, sequence + 1)
            claim = f"{row['security_id']}:{day}"
            book.apply(ledger.DividendEntitlement(event_id=claim, when=moment,
                evidence=ledger.Evidence(ledger.EvidenceStatus.VERIFIED, row['source_url'], moment),
                instrument_id=row['security_id'], claim_id=claim, ex_date=day,
                pay_date=date.fromisoformat(row['pay_date']), amount_per_nominal_share=Decimal(row['amount_usd'])))
        for sequence, key in enumerate((parent, child)):
            moment = ledger.Moment(day, ledger.Phase.CLOSE, sequence)
            mark = ledger.Price(Decimal(values[day,key]['nominal_close_usd']), ledger.PriceBasis.NOMINAL,
                ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'valuation-only close', moment), observed_at=moment)
            book.apply(ledger.SetMark(event_id=f'{key}:{day}', when=moment, evidence=mark.evidence, instrument_id=key, price=mark))
        state = book.state
        assert state.positions == {parent: Decimal(qty), child: Decimal(1)}
        assert state.cash == 0 and state.sellable[child] == 0
        claims = {key: sum((Decimal(r['amount_usd']) * (qty if key == parent else 1)
                  for r in terms if r['security_id'] == key and r['date'] <= str(day)), Decimal(0)) for key in (parent, child)}
        value = qty * Decimal(values[day,parent]['nominal_close_usd']) + Decimal(values[day,child]['nominal_close_usd']) + sum(claims.values())
        valuation = book.valuation(allow_incomplete=True)
        fractions = [c for c in state.receivables.values() if c.kind == 'cash_in_lieu']
        if extra:
            assert len(fractions) == 1 and fractions[0].amount is None and valuation.total is None
            assert valuation.known_subtotal == value
        else:
            assert not fractions and valuation.total == value
        assert sum(c.amount for c in state.receivables.values() if c.amount is not None) == sum(claims.values())
        output[str(day)] = {'parent_close': values[day,parent]['nominal_close_usd'],
                            'child_close': values[day,child]['nominal_close_usd'],
                            'parent_claims': str(claims[parent]), 'child_claims': str(claims[child]),
                            'economic_value_usd': str(valuation.total) if valuation.total is not None else None,
                            'known_subtotal_usd': str(valuation.known_subtotal), 'cash_in_lieu_usd': None if extra else 'not_applicable',
                            'fractional_child_qty': str(fractions[0].underlying_quantity) if extra else '0',
                            'available_cash_usd': str(state.cash), 'child_sellable': str(state.sellable[child])}
    return output


def audit(values):
    marks, actions, _, _, _, tape, halts, trade, _, _ = native.load_inputs(False)
    continuity.extend_positions(marks, actions, tape, halts, trade)
    result = {}
    for symbol, pair in PAIRS.items():
        ex = date.fromisoformat(pair['ex'])
        action = actions[ex][pair['parent']]
        assert action.event_type == 'splits' and action.basis_failure
        gaps = []
        for term in nvent.rows(TERMS):
            if term['security_id'] in (pair['parent'], pair['child']):
                action_at_ex = actions.get(date.fromisoformat(term['date']), {}).get(term['security_id'])
                if action_at_ex is None:
                    gaps.append((term['date'], term['symbol'] + ': dividend absent from original actions'))
                elif action_at_ex.cash_failure:
                    gaps.append((term['date'], term['symbol'] + ': unresolved amount or payment'))
        days = replay(symbol, pair, values)
        fractional = replay(symbol, pair, values, extra=1)
        protocol, inputs = previous.coverage_inputs(include_new_rights=True)
        snapshot = previous.COVERAGE.run(ROOT, protocol, observe_hold=(ex, pair['parent']), **inputs)
        assert snapshot['origin_windows'] == 46
        gates = snapshot['counts_by_layers']['continuity_and_cash']
        assert gates['conservative_inventory_support_complete'] == 0
        windows = []
        for window in snapshot['windows']:
            held = window['layers']['continuity_and_cash']['possible_hold_before_open']
            row = {'origin': window['origin'], 'terminal': window['terminal'], 'held_before_open': held}
            if held:
                terminal = min(window['terminal'], str(END))
                applicable = [d for d in days if d <= terminal]
                assert applicable and terminal in days
                row.update(valued_sessions=len(applicable), last_value=days[terminal],
                    original_source_gaps=[f"{pair['ex']}: unresolved distribution basis",
                                          'child delivery and tradability unconfirmed'] +
                                         [f'{d}: {description}' for d, description in gaps if d <= terminal])
            windows.append(row)
        result[symbol] = {'terms': pair, 'origin_windows': len(windows),
            'eligible_windows': sum(w['held_before_open'] is True for w in windows),
            'eligible_window_session_valuations': sum(w.get('valued_sessions', 0) for w in windows),
            'windows': windows, 'daily_values': days, 'fractional_control_at_end': fractional[str(END)],
            'strict_entry_windows': gates['entry_support_complete'],
            'strict_hold_windows': gates['conservative_inventory_support_complete'],
            'coverage_input_sha256': snapshot['source_sha256']}
    return {'source_sha256': {p.relative_to(ROOT).as_posix(): previous.COVERAGE.digest(p) for p in FILES + [nvent.SESSIONS]},
            'pairs': result, 'price_comparison': {'MRK': 148, 'OGN': 148, 'IBM': 40, 'KD': 40},
            'price_mismatches': 0, 'assumes_no_broker_cash_credit': True, 'child_delivered': False,
            'execution_keys_added': 0, 'strict_admission_changed': False}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path)
    parser.add_argument('--cta-dir', type=Path)
    args = parser.parse_args()
    values = quotes()
    if args.raw_dir:
        verify_raw(args.raw_dir, values)
    if args.cta_dir:
        verify_cta(args.cta_dir)
    payload = json.dumps(audit(values), indent=2) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
