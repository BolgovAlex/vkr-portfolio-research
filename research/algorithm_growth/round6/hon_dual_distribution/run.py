"""Conditional retained HON lot through two distributions, not an execution backtest."""
from argparse import ArgumentParser
import csv
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path

from integration import corporate_events_i1 as ledger
from research.algorithm_growth.round6.aon_continuity import run as aon
from research.algorithm_growth.round6.coverage import valuation_ceiling as baseline
from research.algorithm_growth.round6.nvent_year import run as nvent

HERE = Path(__file__).resolve().parent
ROOT = aon.ROOT
START, SECOND, END = date(2018, 10, 1), date(2018, 10, 29), date(2019, 9, 4)
HON, GTX, REZI = 'CUSIP.438516106', 'CUSIP.366505105', 'CUSIP.76118Y104'
KEYS = {'HON': HON, 'GTX': GTX, 'REZI': REZI}
ARCHIVES = {
    ('nasdaq', 'HON'): 'f915f3d4f1b72a210849c648357c2ab62d8694209f8d3e663faa3b0ff9075e2d',
    ('nasdaq', 'GTX'): '1cb875a9387708e774ad99a7fd273f565e689fca8ec5ce2455b9d17365480bf1',
    ('nasdaq', 'REZI'): 'fc543b096d0555b13d7e982385584b7e82cf916430a06bcbfd3d5613baf9a1d6',
    ('yahoo', 'HON'): '3aa8fc7da9d43aadc929327dc4ff552d4a2736b0b9c9ceda145544716d839a31',
    ('yahoo', 'GTX'): '90560c8a87bb27102c80667a04df0b17e08553dd80440df6e5e5aad5ffb69ec7',
    ('yahoo', 'REZI'): '8546115dc7642a87c6ebc5ed3d5aff9f15b98849706695131eb7ed217439a7e1',
}
SOURCES = {
    'GTX': 'https://www.sec.gov/Archives/edgar/data/773840/000119312518288474/d584530d8k.htm',
    'REZI': 'https://www.sec.gov/Archives/edgar/data/773840/000119312518309906/d646107d8k.htm',
}
DIVIDENDS = [
    ('2018-11-15', '2018-11-16', '2018-12-07', 'https://www.honeywell.com/us/en/news/press-releases/2018/09/honeywell-to-increase-dividend-by-10percent-effective-in-fourth-quarter-2018'),
    ('2019-02-21', '2019-02-22', '2019-03-08', 'https://www.honeywell.com/us/en/news/press-releases/2019/02/honeywell-announces-quarterly-dividend'),
    ('2019-05-23', '2019-05-24', '2019-06-14', 'https://www.honeywell.com/us/en/news/press-releases/2019/04/honeywell-announces-quarterly-dividend'),
    ('2019-08-15', '2019-08-16', '2019-09-06', 'https://www.honeywell.com/us/en/news/press-releases/2019/07/honeywell-announces-quarterly-dividend'),
]


def read_raw(kind, symbol):
    path = HERE / 'raw' / f'{kind}_{symbol}.csv'
    assert aon.coverage.digest(path) == ARCHIVES[kind, symbol]
    fmt = '%m/%d/%Y' if kind == 'nasdaq' else '%Y-%m-%d'
    parsed = {}
    for line, row in enumerate(nvent.rows(path), 2):
        day = datetime.strptime(row['Date'], fmt).date()
        if not START <= day <= END:
            continue
        close, low, high = (nvent.decimal_field(row[k]) for k in ('Close', 'Low', 'High'))
        volume = int(nvent.decimal_field(row['Volume']))
        assert day not in parsed and 0 < low <= close <= high and volume > 0
        parsed[day] = (line, nvent.cents(close), volume)
    return parsed


def prices():
    days = [date.fromisoformat(r['session_date']) for r in nvent.rows(nvent.SESSIONS)
            if START <= date.fromisoformat(r['session_date']) <= END]
    assert len(days) == 233 and sum(d >= SECOND for d in days) == 213
    extracts = json.loads((HERE / 'cta_extract.json').read_text())
    first_days = [d for d in days if d < SECOND]
    assert len(first_days) == 20 and set(extracts) == {d.strftime('%Y%m%d') for d in first_days}
    out, comparisons = {}, {}
    for symbol, key in KEYS.items():
        relevant = [d for d in days if symbol != 'REZI' or d >= SECOND]
        raw = {}
        for kind in ('nasdaq', 'yahoo'):
            raw[kind] = read_raw(kind, symbol)
            assert all(d in raw[kind] for d in relevant)
        mismatches = []
        for d in relevant:
            nl, np, nv = raw['nasdaq'][d]
            yl, yp, yv = raw['yahoo'][d]
            if np != yp:
                mismatches.append(str(d))
            close = np
            source = 'nasdaq_and_yahoo'
            if symbol == 'HON' and d < SECOND:
                entry = extracts[d.strftime('%Y%m%d')]
                fields = next(csv.reader([entry['raw']]))
                assert fields[:3] == ['Equity', 'Con_EOD', 'A'] and fields[5] == 'HON' and fields[7] == 'NYSE'
                close = Decimal(fields[11].lstrip('_'))
                assert close > 0
                source = 'cta_con_eod'
            else:
                assert np == yp
            out[d, key] = {'close': close, 'source': source, 'nasdaq_line': nl, 'nasdaq_close': np,
                           'nasdaq_volume': nv, 'yahoo_line': yl, 'yahoo_close': yp, 'yahoo_volume': yv}
        assert mismatches == ([str(d) for d in first_days] if symbol == 'HON' else [])
        comparisons[symbol] = {'sessions': len(relevant), 'archive_mismatches': mismatches}
    for d, entry in json.loads((HERE / 'cta_anchors.json').read_text()).items():
        day = datetime.strptime(d, '%Y%m%d').date()
        for item in entry['rows']:
            fields = next(csv.reader([item['raw']]))
            symbol = fields[5] if d == '20181231' else fields[3].strip()
            close = Decimal(fields[11].lstrip('_') if d == '20181231' else fields[7])
            assert out[day, KEYS[symbol]]['close'] == close
    assert [out[END, k]['close'] for k in (HON, GTX, REZI)] == list(map(Decimal, ('167.14', '10.00', '13.38')))
    return days, out, comparisons


def replay(days, quotes):
    moment = ledger.Moment('2018-09-28', ledger.Phase.CLOSE)
    book = ledger.Ledger([ledger.Instrument(HON, 'HON'), ledger.Instrument(GTX, 'GTX'), ledger.Instrument(REZI, 'REZI')],
                         cash=0, positions={HON: 30}, as_of=moment, data_mode=ledger.DataMode.SYNTHETIC)
    output = {}
    for day in days:
        if day in (START, SECOND):
            symbol, child, ratio = ('GTX', GTX, Fraction(1, 10)) if day == START else ('REZI', REZI, Fraction(1, 6))
            moment = ledger.Moment(day, ledger.Phase.BEFORE_OPEN)
            book.apply(ledger.SpinOff(event_id=f'HON-{symbol}', when=moment,
                       evidence=ledger.Evidence(ledger.EvidenceStatus.VERIFIED, SOURCES[symbol], moment),
                       ex_date=day, parent_id=HON, child_id=child, ratio=ratio, delivered=False,
                       legal_distribution_date=day, eligible_nominal_qty=Decimal(30)))
        for ex, record, pay, url in DIVIDENDS:
            if str(day) == ex:
                moment = ledger.Moment(day, ledger.Phase.BEFORE_OPEN, 1)
                book.apply(ledger.DividendEntitlement(event_id=f'div:{ex}', when=moment,
                    evidence=ledger.Evidence(ledger.EvidenceStatus.VERIFIED, url, moment),
                    instrument_id=HON, claim_id=f'div:{ex}', ex_date=day,
                    pay_date=date.fromisoformat(pay), amount_per_nominal_share=Decimal('0.82')))
        keys = (HON, GTX, REZI) if day >= SECOND else (HON, GTX)
        for sequence, key in enumerate(keys):
            moment = ledger.Moment(day, ledger.Phase.CLOSE, sequence)
            mark = ledger.Price(quotes[day, key]['close'], ledger.PriceBasis.NOMINAL,
                ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'valuation-only close', moment), observed_at=moment)
            book.apply(ledger.SetMark(event_id=f'mark:{key}:{day}', when=moment,
                evidence=mark.evidence, instrument_id=key, price=mark))
        state = book.state
        expected_positions = {HON: Decimal(30), GTX: Decimal(3)}
        if day >= SECOND:
            expected_positions[REZI] = Decimal(5)
        assert state.positions == expected_positions and state.cash == 0
        assert state.sellable[GTX] == 0 and (day < SECOND or state.sellable[REZI] == 0)
        rights = sum((Decimal('24.60') for ex, _, _, _ in DIVIDENDS if ex <= str(day)), Decimal(0))
        assert sum(c.amount for c in state.receivables.values()) == rights
        value = sum((state.positions[k] * quotes[day, k]['close'] for k in keys), Decimal(0)) + rights
        assert book.valuation().total == value
        output[str(day)] = {'hon_close': str(quotes[day, HON]['close']), 'gtx_close': str(quotes[day, GTX]['close']),
                            'rezi_close': str(quotes[day, REZI]['close']) if day >= SECOND else None,
                            'dividend_claims_usd': str(rights), 'economic_value_usd': str(value), 'available_cash_usd': '0'}
    assert Decimal(output[str(END)]['economic_value_usd']) == Decimal('5209.50')
    return output


def windows():
    protocol, marks, moves, settings = aon.coverage_inputs()
    settings['include_missing_hold_marks'] = False
    snap = aon.coverage.run(ROOT, protocol, valuation_paths=(*marks, aon.MARKS, baseline.early.MARKS,
                            baseline.late.MARKS, baseline.latest.MARKS), identity_path=(moves, aon.MOVE_TERMS),
                            observe_hold=(START, HON), **settings)
    assert snap['origin_windows'] == 46
    rows = [{'origin': r['origin'], 'terminal': r['terminal'],
             'held_before_open': r['layers']['continuity_and_cash']['possible_hold_before_open']}
            for r in snap['windows']]
    assert sum(r['held_before_open'] is True for r in rows) == 12
    return rows, snap['source_sha256']


def audit():
    days, quotes, comparisons = prices()
    values = replay(days, quotes)
    rows, source_hashes = windows()
    for row in rows:
        if row['held_before_open']:
            terminal = min(row['terminal'], str(END))
            row['valued_sessions'] = sum(str(d) <= terminal for d in days)
            row['last_value'] = values[terminal]
            row['original_source_gaps'] = [
                '2018-10-01: original HON split basis unresolved; GTX delivery and tradability unconfirmed']
            if terminal >= str(SECOND):
                row['original_source_gaps'].append(
                    '2018-10-29: original HON split basis unresolved; REZI delivery and tradability unconfirmed')
            for ex, _, _, _ in DIVIDENDS[1:]:
                if terminal >= ex:
                    row['original_source_gaps'].append(f'{ex}: HON dividend absent from original actions and old supplements')
            if terminal >= DIVIDENDS[0][0]:
                row['original_source_gaps'].append('dividend broker cash credit unconfirmed')
    source_files = [HERE / 'cta_extract.json', HERE / 'cta_anchors.json', nvent.SESSIONS] + [HERE / 'raw' / f'{k}_{s}.csv' for k, s in ARCHIVES]
    return {'source_sha256': {p.relative_to(ROOT).as_posix(): aon.coverage.digest(p) for p in source_files},
            'coverage_input_sha256': source_hashes, 'origin_windows': len(rows),
            'eligible_windows': sum(r['held_before_open'] is True for r in rows),
            'eligible_window_session_valuations': sum(r.get('valued_sessions', 0) for r in rows),
            'windows': rows, 'price_comparison': comparisons,
            'price_source_rows': [{'date': str(d), 'security_id': key, **{k: str(v) for k, v in row.items()}}
                                  for (d, key), row in sorted(quotes.items())],
            'daily_values': values, 'dividend_terms': DIVIDENDS, 'assumes_no_broker_cash_credit': True,
            'gtx_delivered': False, 'rezi_delivered': False, 'execution_keys_added': 0}


def verify_cta(directory):
    extracts = json.loads((HERE / 'cta_extract.json').read_text())
    anchors = json.loads((HERE / 'cta_anchors.json').read_text())
    for day, entry in {**extracts, **anchors}.items():
        path = directory / f'CTA.Summary.EODSUM.{day}.csv'
        assert aon.coverage.digest(path) == entry['sha256']
        lines = path.read_text().splitlines()
        for item in entry.get('rows', [entry]):
            assert lines[item['line'] - 1] == item['raw']


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--cta-dir', type=Path)
    args = parser.parse_args()
    if args.cta_dir:
        verify_cta(args.cta_dir)
    payload = json.dumps(audit(), indent=2) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
