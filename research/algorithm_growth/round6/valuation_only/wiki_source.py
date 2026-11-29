"""Verify both retained HSIC excerpts against the frozen WIKI archive."""

from argparse import ArgumentParser
import csv
from decimal import Decimal
from hashlib import file_digest
from io import StringIO
from pathlib import Path
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
SHA256 = 'adfd226694c6f3ec2c56b585d973764180a39a3ec516601721e90096dc1de94f'
EARLY = HERE / 'hsic_wiki_close.csv'
WITNESSES = HERE / 'hsic_wiki_witness.csv'


def csv_text(header, rows):
    buffer = StringIO()
    writer = csv.writer(buffer, lineterminator='\n')
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue()


def extract(archive):
    with archive.open('rb') as stream:
        assert file_digest(stream, 'sha256').hexdigest() == SHA256
    with ZipFile(archive) as packet, packet.open('WIKI_PRICES.csv') as raw:
        header = next(raw).decode('ascii')
        selected = (line.decode('ascii') for line in raw if line.startswith(b'HSIC,')
                    and b'2017-09-15' <= line[5:15] <= b'2018-03-27')
        records = sorted(csv.DictReader(selected, fieldnames=next(csv.reader([header]))),
                         key=lambda row: row['date'])
    dates = [row['date'] for row in records]
    assert len(dates) == len(set(dates)) == 132
    assert [row['date'] for row in records if Decimal(row['split_ratio']) != 1] == ['2017-09-15']
    assert Decimal(records[0]['split_ratio']) == 2
    for row in records:
        low, opening, close, high = (Decimal(row[key]) for key in ('low', 'open', 'close', 'high'))
        assert low > 0 and low <= opening <= high and low <= close <= high
        assert Decimal(row['volume']) > 0
    early = [(row['date'], 'CUSIP.806407102', row['ticker'], row['close'], 'valuation_only', False)
             for row in records if row['date'] < '2018-02-13']
    overlap = [(row['date'], row['close']) for row in records if row['date'] >= '2018-02-13']
    return {
        EARLY: csv_text(('date','security_id','ticker','nominal_close_usd','scope','execution_allowed'), early),
        WITNESSES: csv_text(('date','wiki_unadjusted_close_usd'), overlap),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    args = parser.parse_args()
    for path, expected in extract(args.archive).items():
        assert path.read_text() == expected, path
    print('Verified 102 retained prices and 30 overlap witnesses against the WIKI archive')


if __name__ == '__main__':
    main()
