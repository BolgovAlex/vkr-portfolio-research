"""Сверка справочника CTA на 20:00 ET с ценой закрытия в дни смены биржи."""

from argparse import ArgumentParser
import csv
from hashlib import sha1, sha256
from io import StringIO
import json
from pathlib import Path
from urllib.request import urlopen


HERE = Path(__file__).resolve().parent
SOURCE = 'https://ftp.nyse.com/cta_symbol_files/'
FILES = {
    '2025-05-05': '877c60f2626fac2aad28bf2e55e683793f0f2e8a2c804560794d4f33dda8534f',
    '2025-11-04': '02b9dd85a89f8ad46cc3bf772630cdeb5d0d0b336617576d542ccdcdda4255d9',
    '2025-11-07': '53d44f2e0da31c01afee32d3a91f30d30647cdc89c5da8fcf5da704bad13afa3',
    '2025-11-10': '4e64909888ddf75ad6b2c3a7c2b093d49cdc93d11b63c6eed5df6179b7b90c21',
    '2025-11-11': 'a9b6ee0c33ea759c5f8433c17dc4d7b813eb1ef3879c2acb1c58a79caccd8291',
    '2025-12-05': '03ca716e65e4b5029db89f083f35fe72422ead36f6cd392c80314ab6e4c1e7f0',
    '2025-12-08': '7b163b3862f01ee63a1801c1536ae10d27a8fa1526e118e803f1fb438bceba8d',
    '2025-12-09': 'a0cd31fcb3788b983635354ba982998a7b4c5b146d90ee1ebb7404e541249c9d',
}
TRANSFER_QUOTES_GIT_BLOB = '6f9fe16e9bacdadecae19f1bacca9ddbcaf7a925'


def read_snapshot(date, raw, download):
    name = f"CTA.Symbol.File.{date.replace('-', '')}.csv"
    path = raw / name
    if download and not path.is_file():
        with urlopen(SOURCE + name, timeout=30) as stream:
            body = stream.read()
            assert len(body) == int(stream.headers['Content-Length'])
        assert sha256(body).hexdigest() == FILES[date], date
        path.write_bytes(body)
    body = path.read_bytes()
    assert sha256(body).hexdigest() == FILES[date], date
    table = csv.DictReader(StringIO(body.decode('utf-8-sig')))
    assert len(table.fieldnames) == 18 and table.fieldnames[0] == 'Symbol'
    previous_field = table.fieldnames[1]
    assert previous_field == ('Reserved1' if date < '2025-11-03' else 'PriorSymbol'), date
    selected = {}
    for row in table:
        symbol = row['Symbol'].strip()
        if symbol in {'IBM', 'FI', 'FISV', 'WMT', 'DDX'}:
            assert symbol not in selected
            selected[symbol] = {'primary_venue_code': row['PrimaryListingMarketParticipantID'].strip(),
                                'prior_symbol': row[previous_field].strip() or None}
    assert selected['IBM']['primary_venue_code'] == 'N'
    return {'file': name, 'bytes': len(body), 'sha256': FILES[date], 'previous_symbol_column': previous_field,
            'selected': selected}


def audit(raw, transfer_prices, download):
    body = transfer_prices.read_bytes()
    blob = sha1(f'blob {len(body)}\0'.encode() + body).hexdigest()
    assert blob == TRANSFER_QUOTES_GIT_BLOB
    prices = json.loads(body)['transfer_session_cta']
    snapshots = {day: read_snapshot(day, raw, download) for day in FILES}
    assert snapshots['2025-11-04']['selected']['DDX']['prior_symbol'] == 'DSCF'
    comparisons = []
    for key, history in {'FI': ('2025-11-07', '2025-11-10', '2025-11-11'),
                         'WMT': ('2025-12-05', '2025-12-08', '2025-12-09')}.items():
        prior, last_nyse, next_session = history
        assert snapshots[prior]['selected'][key]['primary_venue_code'] == 'N'
        assert key not in snapshots[last_nyse]['selected'] and key not in snapshots[next_session]['selected']
        assert prices[last_nyse][key]['primary_cta_code'] == 'NYSE'
        comparisons.append({'ticker_at_nyse': key, 'preceding_nyse_session': prior, 'last_nyse_session': last_nyse,
                            'next_session': next_session, 'last_nyse_close_usd': prices[last_nyse][key]['primary_cta_close_usd'],
                            'present_in_last_nyse_day_2000_cta_snapshot': False})
    return {'source': SOURCE, 'snapshots': snapshots, 'transfer_comparisons': comparisons}


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--raw', type=Path, required=True)
    p.add_argument('--transfer-prices', type=Path, required=True)
    p.add_argument('--download', action='store_true')
    p.add_argument('--check', action='store_true')
    args = p.parse_args()
    args.raw.mkdir(parents=True, exist_ok=True)
    output = json.dumps(audit(args.raw, args.transfer_prices, args.download), indent=2) + '\n'
    path = HERE / 'symbol_evidence.json'
    if args.check:
        assert path.read_text() == output
    else:
        path.write_text(output)


if __name__ == '__main__':
    main()
