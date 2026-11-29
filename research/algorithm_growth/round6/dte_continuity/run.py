"""Conditional DTE/DTM retained-lot ledger, not an execution or annual return backtest."""
from argparse import ArgumentParser
import csv
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from integration import corporate_events_i1 as ledger
from research.algorithm_growth.round6.aon_continuity import run as aon
from research.algorithm_growth.round6.coverage import valuation_ceiling as baseline
from research.algorithm_growth.round6.nvent_year import run as nvent
from tools.data_foundation import s04_close_replay as native
from tools.data_foundation import s04_replay_continuity as continuity

HERE = Path(__file__).resolve().parent
ROOT = aon.ROOT
EX, END = date(2021, 7, 1), date(2021, 12, 31)
PARENT, CHILD = 'CUSIP.233331107', 'CUSIP.23345M107'
TERMS = HERE / 'terms.csv'
OCC = 'https://infomemo.theocc.com/infomemos?number=48915'
ARCHIVES = {
    ('nasdaq', 'DTE'): '62821944c755d5a6908230321c630baa6743f8f4cda353e8dc8ae415189fbfea',
    ('nasdaq', 'DTM'): '1ef00143f574b56fc3b36b820feb1b4da7459b6f134c0d5dd04c107a463c4980',
    ('yahoo', 'DTE'): '8a4d4e809958d03fb1c50ea322740efa0421a857699ec1edb60585c87ae7c12d',
    ('yahoo', 'DTM'): '7f440197e89157e5abbd954df61593b01c5d92ab7f9893651c7ab28bd51a3575',
}


def prices():
    days = [date.fromisoformat(row['session_date']) for row in nvent.rows(nvent.SESSIONS)
            if EX <= date.fromisoformat(row['session_date']) <= END]
    assert len(days) == 128
    extracts = json.loads((HERE / 'cta_extract.json').read_text())
    expected = {'20210701': ('111.88', '42.02'), '20210706': ('112.30', '43.00'),
                '20211231': ('119.54', '47.98')}
    for d, pair in expected.items():
        rows = extracts[d]['rows']
        for i, symbol in enumerate(('DTE', 'DTM')):
            consolidated, participant = rows[2*i:2*i+2]
            for row in (consolidated, participant):
                fields = next(csv.reader([row['raw']]))
                assert fields[3:6] == [symbol, 'Equity', 'NYSE']
                assert Decimal(fields[7]) == Decimal(pair[i])
            if d == '20210706' and symbol == 'DTM':
                assert next(csv.reader([participant['raw']]))[10] == '42.700000'
                assert '_20:04:01.255' in consolidated['raw'] and '_20:04:01.255' in participant['raw']
    out, comparisons = {}, {}
    for symbol, key in (('DTE', PARENT), ('DTM', CHILD)):
        raw = {}
        for kind in ('nasdaq', 'yahoo'):
            spec = {'sha256': ARCHIVES[kind, symbol], 'date_format': '%m/%d/%Y' if kind == 'nasdaq' else '%Y-%m-%d'}
            raw[kind] = nvent.read_raw(kind, HERE / 'raw' / f'{kind}_{symbol}.csv', {kind: spec})
            assert all(d in raw[kind] for d in days)
        mismatches = []
        for d in days:
            nline, nprice, nvolume = raw['nasdaq'][d]
            yline, yprice, yvolume = raw['yahoo'][d]
            if nprice != yprice:
                mismatches.append((str(d), str(nprice), str(yprice)))
            out[d, key] = {'close': nprice, 'nasdaq_line': nline, 'nasdaq_volume': nvolume,
                           'yahoo_line': yline, 'yahoo_close': yprice, 'yahoo_volume': yvolume}
        assert mismatches == ([] if symbol == 'DTE' else [('2021-07-06', '43.00', '44.08')])
        comparisons[symbol] = {'sessions': len(days), 'matches': len(days)-len(mismatches), 'mismatches': mismatches}
    for d, pair in expected.items():
        for key, price in zip((PARENT, CHILD), pair):
            assert out[date(int(d[:4]), int(d[4:6]), int(d[6:])), key]['close'] == Decimal(price)
    for row in nvent.rows(HERE / 'anchors.csv'):
        anchor = nvent.cents(Decimal(row['value_usd']) / Decimal(row['shares']))
        assert anchor == out[date.fromisoformat(row['date']), row['security_id']]['close']
    return days, out, comparisons


def replay(days, quotes):
    followup = aon.previous.prior.kohls.components.intuitive.later.followup
    assert followup.check_terms(TERMS) == {'DTE': 2, 'DTM': 2}
    terms = nvent.rows(TERMS)
    moment = ledger.Moment('2021-06-30', ledger.Phase.CLOSE)
    book = ledger.Ledger([ledger.Instrument(PARENT, 'DTE'), ledger.Instrument(CHILD, 'DTM')],
                         cash=0, positions={PARENT: 2}, as_of=moment, data_mode=ledger.DataMode.SYNTHETIC)
    moment = ledger.Moment(EX, ledger.Phase.BEFORE_OPEN)
    book.apply(ledger.SpinOff(event_id='DTE-DTM', when=moment,
               evidence=ledger.Evidence(ledger.EvidenceStatus.VERIFIED, OCC, moment), ex_date=EX,
               parent_id=PARENT, child_id=CHILD, ratio=Decimal('0.5'), delivered=False,
               legal_distribution_date=EX, eligible_nominal_qty=Decimal(2)))
    output = {}
    for day in days:
        for sequence, row in enumerate(r for r in terms if r['date'] == str(day)):
            moment = ledger.Moment(day, ledger.Phase.BEFORE_OPEN, sequence)
            claim = f"{row['security_id']}:{day}"
            book.apply(ledger.DividendEntitlement(event_id=claim, when=moment,
                evidence=ledger.Evidence(ledger.EvidenceStatus.VERIFIED, row['source_url'], moment),
                instrument_id=row['security_id'], claim_id=claim, ex_date=day,
                pay_date=date.fromisoformat(row['pay_date']), amount_per_nominal_share=Decimal(row['amount_usd'])))
        for sequence, key in enumerate((PARENT, CHILD)):
            moment = ledger.Moment(day, ledger.Phase.CLOSE, sequence)
            mark = ledger.Price(quotes[day,key]['close'], ledger.PriceBasis.NOMINAL,
                ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'valuation-only close', moment), observed_at=moment)
            book.apply(ledger.SetMark(event_id=f'mark:{key}:{day}', when=moment,
                evidence=mark.evidence, instrument_id=key, price=mark))
        state = book.state
        assert state.positions == {PARENT: Decimal(2), CHILD: Decimal(1)}
        assert state.cash == 0 and state.sellable[CHILD] == 0
        rights = {key: sum((Decimal(r['amount_usd']) * (2 if key == PARENT else 1)
                  for r in terms if r['security_id'] == key and r['date'] <= str(day)), Decimal(0))
                  for key in (PARENT, CHILD)}
        assert sum(c.amount for c in state.receivables.values()) == sum(rights.values())
        value = 2 * quotes[day,PARENT]['close'] + quotes[day,CHILD]['close'] + sum(rights.values())
        assert book.valuation().total == value
        output[str(day)] = {'dte_close': str(quotes[day,PARENT]['close']), 'dtm_close': str(quotes[day,CHILD]['close']),
                            'dte_claims': str(rights[PARENT]), 'dtm_claims': str(rights[CHILD]),
                            'economic_value_usd': str(value), 'available_cash_usd': '0'}
    assert output['2021-12-31']['economic_value_usd'] == '291.680'
    return output


def windows():
    protocol, marks, moves, settings = aon.coverage_inputs()
    settings['include_missing_hold_marks'] = False
    snap = aon.coverage.run(ROOT, protocol, valuation_paths=(*marks, aon.MARKS, baseline.early.MARKS,
                            baseline.late.MARKS, baseline.latest.MARKS), identity_path=(moves, aon.MOVE_TERMS),
                            observe_hold=(EX, PARENT), **settings)
    assert snap['origin_windows'] == 46
    rows = [{'origin': r['origin'], 'terminal': r['terminal'],
             'held_before_open': r['layers']['continuity_and_cash']['possible_hold_before_open']}
            for r in snap['windows']]
    return rows, snap['source_sha256']


def audit():
    marks, actions, _, _, _, tape, halts, trade, _, _ = native.load_inputs(False)
    continuity.extend_positions(marks, actions, tape, halts, trade)
    spin = actions[EX][PARENT]
    assert spin.event_type == 'splits' and spin.basis_failure
    september = actions[date(2021, 9, 17)][PARENT]
    assert september.event_type == 'dividends' and september.cash_failure
    assert actions.get(date(2021, 12, 17), {}).get(PARENT) is None
    assert all(actions.get(d, {}).get(CHILD) is None for d in (date(2021, 9, 17), date(2021, 12, 17)))
    days, quotes, comparisons = prices()
    values = replay(days, quotes)
    rows, source_hashes = windows()
    for row in rows:
        if row['held_before_open']:
            terminal = min(row['terminal'], str(END))
            row['valued_sessions'] = sum(str(d) <= terminal for d in days)
            row['last_value'] = values[terminal]
            row['original_source_gaps'] = ['2021-07-01: unresolved DTE distribution basis',
                                           'DTM delivery and tradability unconfirmed']
            if terminal >= '2021-09-17':
                row['original_source_gaps'].append('2021-09-17: unresolved DTE cash amount and payment')
                row['original_source_gaps'].append('2021-09-17: DTM dividend absent from original actions')
            if terminal >= '2021-12-17':
                row['original_source_gaps'].append('2021-12-17: DTE dividend absent from original actions')
                row['original_source_gaps'].append('2021-12-17: DTM dividend absent from original actions')
    source_files = [TERMS, HERE / 'anchors.csv', HERE / 'cta_extract.json', nvent.SESSIONS] + [HERE / 'raw' / f'{k}_{s}.csv' for k,s in ARCHIVES]
    return {'source_sha256': {p.relative_to(ROOT).as_posix(): aon.coverage.digest(p) for p in source_files},
            'coverage_input_sha256': source_hashes, 'windows': rows, 'origin_windows': len(rows),
            'eligible_windows': sum(r['held_before_open'] is True for r in rows),
            'eligible_window_session_valuations': sum(r.get('valued_sessions', 0) for r in rows),
            'price_comparison': comparisons,
            'price_source_rows': [{'date': str(day), 'security_id': key,
                                   **{k: str(v) for k, v in row.items()}}
                                  for (day, key), row in sorted(quotes.items())],
            'daily_values': values, 'assumes_no_broker_cash_credit': True,
            'child_delivered': False, 'execution_keys_added': 0}


def verify_cta(directory):
    extracts = json.loads((HERE / 'cta_extract.json').read_text())
    for day, source in extracts.items():
        path = directory / f'dte_cta_{day}.csv'
        assert aon.coverage.digest(path) == source['sha256']
        lines = path.read_text().splitlines()
        assert lines[1] == source['header']
        for row in source['rows']:
            assert lines[row['line'] - 1] == row['raw']


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--cta-dir', type=Path, help='directory containing full dte_cta_YYYYMMDD.csv sources')
    args = parser.parse_args()
    if args.cta_dir is not None:
        verify_cta(args.cta_dir)
    payload = json.dumps(audit(), indent=2) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
