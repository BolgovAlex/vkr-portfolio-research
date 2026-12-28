"""Price whole-share rights at three S04 stops using retained public CTA quotes."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from csv import DictReader, reader
from datetime import date
from decimal import Decimal as D
from io import StringIO
from pathlib import Path
from urllib.error import HTTPError

from tools.data_foundation import s04_r4_rights as rights
from tools.data_foundation.sources_cta_summary import INDEX, get
from tools.stage_close.s03 import file_info, load_json, save_json


ledger = rights.ledger
ROOT = rights.ROOT
OUT = ROOT / 'research/stages/s04/evidence_r4/spinoff_marks'
PROTOCOL = OUT / 'protocol.json'
BASE = OUT.parent / 'replay.json'
CASH_SERIES = OUT.parent / 'cash_series/replay.json'


def download(job):
    day, symbols = job
    stamp = date.fromisoformat(day).strftime('%Y%m%d')
    url = f'{INDEX}CTA.Summary.EODSUM.{stamp}.csv'
    if stamp in ('20150701', '20160930'):
        url += f'?date={stamp}'
    try:
        body, receipt = get(url)
    except HTTPError as error:
        assert error.code in (429, 500, 502, 503, 504), url
        alternative = f'{INDEX}CTA.Summary.EODSUM.{stamp}.csv?session={stamp}'
        body, receipt = get(alternative)
    banner, header, *lines = body.splitlines(keepends=True)
    assert next(reader([header.decode('ascii')]))[5:8] == ['Symbol', 'Suffix', 'PartId']
    normalized = ' '.join(banner.decode('ascii').split()).replace(' 0', ' ')
    session = date.fromisoformat(day)
    assert f'{session:%b} {session.day} ' in normalized and str(session.year) in normalized
    retained = []
    for number, line in enumerate(lines, 3):
        fields = line.split(b',', 8)
        if (len(fields) >= 8 and fields[0] == b'Equity' and fields[1] in (b'Con_EOD', b'Part_EOD')
                and fields[5].decode('ascii').strip() in symbols):
            retained.append((number, line))
    subset = b''.join([banner, header, *(line for _, line in retained)])
    filename = f'cta_{stamp}.csv'
    (OUT / filename).write_bytes(subset)
    return day, {**receipt, 'filename': filename, 'retained_sha256': rights.digest(subset),
                 'retained_original_lines': [number for number, _ in retained]}


def quote(receipt, symbol):
    body = (OUT / receipt['filename']).read_bytes()
    assert rights.digest(body) == receipt['retained_sha256']
    rows = list(zip(receipt['retained_original_lines'],
                    DictReader(StringIO(body.decode('ascii').split('\n', 1)[1])), strict=True))
    allowed = {row['Suffix'].strip() for _, row in rows if row['Symbol'].strip() == symbol
               and row['MsgType'] == 'Con_EOD' and row['Suffix'].strip() in ('', 'XD')}
    assert len(allowed) == 1, (receipt['filename'], symbol, allowed)
    suffix = allowed.pop()
    original, cons = rights.exact_cta(rows, symbol, suffix, 'Con_EOD')
    _, nyse = rights.exact_cta(rows, symbol, suffix, 'Part_EOD', 'NYSE')
    assert cons['Network'] == nyse['Network'] == 'A'
    assert cons['PrClsDate'].strip() == nyse['PrClsDate'].strip() == ''
    price = D(cons['LastPrice'].strip('_'))
    assert price == D(nyse['LastPrice'].strip('_')) > 0
    assert int(cons['TotVolume']) >= int(nyse['TotVolume']) > 0
    return {'usd': str(price), 'consolidated_volume': int(cons['TotVolume']), 'nyse_volume': int(nyse['TotVolume']),
            'suffix': suffix, 'source': receipt['url'], 'consolidated_line': original}


def verify_event(event, receipts, controls):
    parent, child = event['parent_id'], event['child_id']
    ticker, child_ticker = event['parent'], event['child']
    prior_day, boundary_day, next_day = event['sessions']
    found = [row for row in controls if row['unknown'] and
             (row['unknown']['day'], row['unknown']['key']) == (boundary_day, parent)]
    assert len(found) == 2
    shares, ratio = D(event['quantity']), D(event['ratio'])
    child_shares = shares * ratio
    assert child_shares == child_shares.to_integral_value()
    for row in found:
        stop = row['unknown']
        assert D(stop['held_units']) == D(stop['state_at_stop']['positions'][parent]) == shares
        assert child not in stop['state_at_stop']['positions']
    closes = {day: {sym: quote(receipts[day], sym) for sym in symbols}
              for day, symbols in ((prior_day, [ticker]), (boundary_day, [ticker, child_ticker]),
                                   (next_day, [ticker, child_ticker]))}
    for symbol, price in event.get('issuer_close_check', {}).items():
        assert D(closes[boundary_day][symbol]['usd']) == D(price)
    base = rights.moment(prior_day)
    prior_mark = closes[prior_day][ticker]
    account = rights.portfolio([ledger.Instrument(parent, ticker), ledger.Instrument(child, child_ticker)],
                               base, {parent: shares}, {parent: rights.mark(base, prior_mark['usd'], prior_mark['source'])})
    previous_value = account.valuation().total
    booking = rights.moment(boundary_day, ledger.Phase.BEFORE_OPEN)
    evidence = ledger.Evidence(ledger.EvidenceStatus.VERIFIED, event['terms'], booking)
    action = ledger.SpinOff(event_id=f'spinoff:{parent}', when=booking, parent_id=parent, child_id=child,
                            evidence=evidence, ratio=ratio, ex_date=booking.day,
                            legal_distribution_date=date.fromisoformat(event['distribution']), delivered=False)
    assert account.apply(action).cash_delta == 0
    values = {prior_day: str(previous_value)}
    for day in (boundary_day, next_day):
        for i, (key, symbol) in enumerate(((parent, ticker), (child, child_ticker))):
            when, q = rights.moment(day, sequence=i), closes[day][symbol]
            mark = rights.mark(when, q['usd'], q['source'])
            account.apply(ledger.SetMark(event_id=f'close:{key}:{day}', instrument_id=key, when=when,
                                         price=mark, evidence=mark.evidence))
        value = account.valuation().total
        assert value == shares * D(closes[day][ticker]['usd']) + child_shares * D(closes[day][child_ticker]['usd'])
        assert account.state.sellable == {parent: shares, child: 0}
        assert account.state.cash == 0 and not account.state.receivables
        values[day] = str(value)
    return {'event': f'{ticker}/{child_ticker}', 'parent_units': str(shares), 'child_units': str(child_shares),
            'child_sellable': '0', 'confirmed_delivery_date': None, 'available_cash_delta_usd': '0',
            'fractional_claim': False, 'quotes': closes, 'package_valuation_usd': values,
            'matching_nominal_controls': len(found), 'full_path_replayed': False}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--refresh', action='store_true', help='Download any missing source sessions from CTA.')
    args = parser.parse_args()
    protocol = load_json(PROTOCOL)
    manifest = OUT / 'receipts.json'
    if args.refresh:
        jobs = [(day, (e['parent'], e['child'])) for e in protocol['events'] for day in e['sessions']]
        downloaded = load_json(manifest) if manifest.exists() else {}
        errors = {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            pending = {pool.submit(download, job): job[0] for job in jobs if job[0] not in downloaded}
            for future in as_completed(pending):
                try:
                    day, receipt = future.result()
                except (HTTPError, OSError) as error:
                    errors[pending[future]] = str(error)
                else:
                    downloaded[day] = receipt
        save_json(manifest, dict(sorted(downloaded.items())))
        if errors:
            raise SystemExit(f'CTA downloads still missing: {errors}')
    receipts = load_json(manifest)
    controls = {'r4': load_json(BASE)['runs'], 'cash_series': [row['issuer_cash_series']
                for row in load_json(CASH_SERIES)['paired_controls']]}
    events = [verify_event(e, receipts, controls[e['baseline']]) for e in protocol['events']]
    payload = {'protocol': protocol['id'], 'events': events, 'reserved_outcomes_read': False,
               'inputs': [file_info(path) for path in (PROTOCOL, manifest, BASE, CASH_SERIES)],
               'code': [file_info(Path(path)) for path in (__file__, rights.__file__, ledger.__file__)]}
    save_json(OUT / 'result.json', payload)
    for event in events:
        print(event['event'], event['package_valuation_usd'])


if __name__ == '__main__':
    main()
