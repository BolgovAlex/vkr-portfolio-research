"""Compare HON closing prices with every CRSP identifier on six dated sessions."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv

from research.algorithm_growth.round6.published_exit_auction import run
from tools.data_foundation import s04_r5_quotes as quotes


HERE = Path(__file__).resolve().parent
CUSIP = 'CUSIP.438516106'
PERMNO = 10145
CRSP_SHA256 = '0aaf4f22aca6525ddf8500314b019dda65f4a21649a0b57b602dc244d2985ecc'
WINDOWS = (
    ('2018-10-30', '2018-10-31', '2018-11-01'),
    ('2018-11-29', '2018-11-30', '2018-12-03'),
)
CENT = Decimal('0.01')


def dated_prices(path, sessions):
    opts = pacsv.ConvertOptions(include_columns=['date', 'PERMNO', 'PRC'], column_types={'date': pa.date32()})
    targets = pa.array([date.fromisoformat(day) for day in sessions], type=pa.date32())
    grouped = {day: {} for day in sessions}
    with ZipFile(path) as archive, archive.open(archive.namelist()[0]) as source:
        for batch in pacsv.open_csv(source, read_options=pacsv.ReadOptions(block_size=24 << 20),
                                    convert_options=opts):
            matches = batch.filter(pc.is_in(batch.column('date'), targets))
            for row in matches.to_pylist():
                prices = grouped[row['date'].isoformat()]
                if row['PERMNO'] in prices:
                    raise ValueError('Duplicate CRSP price for a dated identifier')
                prices[row['PERMNO']] = row['PRC']
    return grouped


def nyse_close(raw, index, day, ticker):
    known = index[day]
    path = raw / known['published_filename']
    body = path.read_bytes()
    if len(body) != int(known['file_size_bytes']):
        raise ValueError(f'CTA size differs from the index on {day}')
    lines = quotes.retain(date.fromisoformat(day), body, {ticker})
    archived_url = run.exits.cta.INDEX + path.name
    if day == '2018-10-31':
        archived_url += '?session=20181031'
    record = {'date': day, 'url': archived_url, 'lines': lines,
              'retained_sha256': sha256(json.dumps(lines).encode()).hexdigest()}
    close = quotes.decode(record, quotes.read_rows(record), ticker)
    if close['status'] != 'confirmed_fresh' or close['cta_suffix']:
        raise ValueError(f'No ordinary current NYSE closing price for {ticker} on {day}')
    return {'date': day, 'nyse_daily_close_usd': close['nyse_close_usd'],
            'nyse_daily_shares': int(close['nyse_volume']),
            'cta_nyse_line': close['nyse_line'], 'cta_consolidated_line': close['cta_line'],
            'source': {'url': record['url'], 'bytes': len(body), 'sha256': sha256(body).hexdigest()}}


def audit(raw, crsp, auction):
    if run.digest(crsp) != CRSP_SHA256 or run.digest(auction) != run.SOURCE_SHA256:
        raise ValueError('Frozen CRSP or author archive hash differs')
    published = json.loads((HERE / 'result.json').read_text())
    targets = {window[-1] for window in WINDOWS}
    unsupported = {(row['date'], row['security_id']) for row in published['unlinked_candidates']}
    if {(day, CUSIP) for day in targets} != unsupported:
        raise ValueError('HON comparison does not match the frozen unmapped exits')
    tape = {row['session']: row for row in run.exits.apa.rows(run.exits.INDEX)}
    sessions = [day for window in WINDOWS for day in window]
    references = dated_prices(crsp, sessions)
    volumes, _, _ = run.auction_rows(auction, {(day, PERMNO) for day in targets})
    rows = []
    for day in sessions:
        observed = nyse_close(raw, tape, day, 'HON')
        cents = Decimal(observed['nyse_daily_close_usd']).quantize(CENT)
        amounts = {key: Decimal(str(price)).quantize(CENT) for key, price in references[day].items()
                   if price is not None and price > 0}
        matches = sorted(key for key, price in amounts.items() if price == cents)
        if matches != [PERMNO]:
            raise ValueError(f'Price did not identify a unique matching PERMNO on {day}')
        observed.update(positive_crsp_closes=len(amounts), exact_cent_matches=matches)
        if day in targets:
            shares = volumes[day, PERMNO]
            if not shares or shares > observed['nyse_daily_shares']:
                raise ValueError(f'Published auction volume conflicts with NYSE volume on {day}')
            observed['author_auction_shares'] = shares
        rows.append(observed)
    return {'ticker': 'HON', 'cusip': CUSIP, 'permno': PERMNO, 'crsp_sha256': CRSP_SHA256,
            'auction_sha256': run.SOURCE_SHA256, 'sessions': rows,
            'direct_dated_cusip_permno_row': False, 'status_or_fill_records_added': 0}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--crsp', required=True, type=Path)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    data = audit(args.raw, args.crsp, args.source)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + '\n'
    output = HERE / 'hon_identity.json'
    if args.check:
        if payload != output.read_text():
            raise SystemExit('HON identity audit differs')
    else:
        output.write_text(payload)
    print({row['date']: row['exact_cent_matches'] for row in data['sessions']})


if __name__ == '__main__':
    main()
