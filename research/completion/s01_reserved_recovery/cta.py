"""Сверяет даты резерва с публичными дневными итогами CTA и датированным составом S02."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date
from decimal import Decimal
from ftplib import FTP, error_perm, error_temp
from hashlib import sha1, sha256
import json
from pathlib import Path
from time import sleep


HERE = Path(__file__).resolve().parent
PLAN = json.loads((HERE / 'protocol.json').read_text())
MONTHS = 'research/completion/m06_reserved_release_review/by_month.csv'
S02 = 'research/data_foundation/s02/admissions.parquet'


def load_months(root):
    path = root / MONTHS
    assert sha256(path.read_bytes()).hexdigest() == PLAN['frozen_coverage_sha256']
    with path.open(newline='') as archive:
        months = {row['scheduled_trade_date']: row['signal_date'] for row in csv.DictReader(archive)}
    assert len(months) == 48
    return months


def filename(day):
    return f"CTA.Summary.EODSUM.{day.replace('-', '')}.csv"


def targets(months):
    return sorted(set(months) | set(PLAN['pilot_marks']))


def inventory(days):
    by_name = {filename(day): day for day in days}
    listed = {}
    with FTP('ftp.nyse.com', timeout=90) as ftp:
        ftp.login()
        ftp.cwd('/cts_summary_files')

        def match(line):
            fields = line.split(maxsplit=8)
            if len(fields) == 9 and fields[-1] in by_name and fields[0].startswith('-'):
                day = by_name[fields[-1]]
                assert day not in listed
                listed[day] = int(fields[4])

        ftp.dir(match)
    return {'listed_sizes': dict(sorted(listed.items())), 'not_listed': sorted(set(days) - listed.keys())}


def download(days, destination, workers):
    destination.mkdir(parents=True, exist_ok=True)

    def receive(day):
        path = destination / filename(day)
        receipt = destination / f'{day}.size'
        if receipt.is_file() and path.is_file() and path.stat().st_size == int(receipt.read_text()):
            return
        for wait in (0, 12, 35):
            sleep(wait)
            try:
                with FTP('ftp.nyse.com', timeout=90) as ftp:
                    ftp.login()
                    ftp.cwd('/cts_summary_files')
                    ftp.voidcmd('TYPE I')
                    size = ftp.size(path.name)
                    if not path.is_file() or path.stat().st_size != size:
                        partial = path.with_suffix('.incoming')
                        with partial.open('wb') as output:
                            ftp.retrbinary(f'RETR {path.name}', output.write, blocksize=262144)
                        if partial.stat().st_size != size:
                            raise ValueError(f'Несовпадение размера {path.name}')
                        partial.replace(path)
                receipt.write_text(f'{size}\n')
                print(day, size, flush=True)
            except error_perm as error:
                print(day, str(error), flush=True)
                break
            except (error_temp, OSError) as error:
                if wait == 35:
                    print(day, str(error), flush=True)
                continue
            break

    # Анонимный сервер ограничивает число одновременных подключений
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(receive, days))


def price_counts(issue_count, tickers, rows):
    consolidated = {s for s in tickers if rows[s]['cta_consolidated_close_usd'] is not None}
    primary = {s for s in tickers if rows[s]['cta_primary_close_usd'] is not None}
    both = consolidated & primary
    agree = sum(abs(Decimal(rows[s]['cta_consolidated_close_raw']) -
                    Decimal(str(rows[s]['cta_primary_close_usd']))) <= Decimal('0.01') for s in both)
    summary = {'s02_issues': issue_count, 'unique_literal_tickers': len(tickers),
               'consolidated_marks': len(consolidated), 'primary_marks': len(primary),
               'marks_in_both': len(both), 'marks_agree_to_one_cent': agree}
    return summary, primary


def collect(root, months, source):
    import pandas as pd
    from tools.data_foundation import sources_cta_summary as cta

    parser_file = root / 'tools/data_foundation/sources_cta_summary.py'
    assert Path(cta.__file__).resolve() == parser_file.resolve()
    parser = parser_file.read_bytes()
    assert sha1(f'blob {len(parser)}\0'.encode() + parser).hexdigest() == PLAN['cta_parser_git_blob']
    assert sha256((root / S02).read_bytes()).hexdigest() == PLAN['s02_sha256']
    roster = pd.read_parquet(root / S02, columns=['signal_date', 'security_id', 'ticker'])
    assert not roster.duplicated(['signal_date', 'security_id']).any()
    keys = {}
    for day, group in roster.groupby('signal_date'):
        tickers = group.ticker.dropna().astype(str)
        tickers = tickers[tickers.str.len().gt(0)]
        keys[str(pd.Timestamp(day).date())] = (len(group), set(tickers[~tickers.duplicated(keep=False)]))
    daily, gaps, pilot_ticker_sets = {}, [], []
    for day in targets(months):
        path, expected = source / filename(day), source / f'{day}.size'
        if not path.is_file() or not expected.is_file():
            gaps.append(day)
            continue
        data = path.read_bytes()
        assert len(data) == int(expected.read_text())
        tested = {}
        if day in months:
            tested['scheduled'] = keys[months[day]]
        if day in PLAN['pilot_marks']:
            tested['pilot'] = keys[PLAN['pilot_signal']]
        symbols = set().union(*(tickers for _, tickers in tested.values()))
        decoded, _, retained, schema = cta.parse_summary(data, symbols, date.fromisoformat(day))
        decoded_by_symbol = {row['source_symbol']: row for row in decoded}
        assert set(decoded_by_symbol) == symbols and len(decoded) == len(symbols)
        record = {'file': path.name, 'bytes': len(data), 'sha256': sha256(data).hexdigest(),
                  'schema': schema, 'matched_feed_records': retained}
        for key, cohort in tested.items():
            record[key], primary = price_counts(*cohort, decoded_by_symbol)
            if key == 'pilot':
                pilot_ticker_sets.append(primary)
        daily[day] = record
    common = set.intersection(*pilot_ticker_sets) if pilot_ticker_sets else None
    continuous = {'received_marks': len(pilot_ticker_sets), 'required_marks': len(PLAN['pilot_marks']),
                  'tickers_with_every_received_primary_mark': len(common) if common is not None else None,
                  'tickers_with_every_required_primary_mark': len(common)
                  if len(pilot_ticker_sets) == len(PLAN['pilot_marks']) else None}
    return {'requested': targets(months), 'missing': gaps, 'received': daily, 'pilot_continuity': continuous}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--pilot-only', action='store_true')
    parser.add_argument('--inventory', type=Path)
    parser.add_argument('--workers', type=int, choices=(1, 2, 3), default=2)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    months = load_months(args.root)
    if args.inventory:
        receipt = inventory(targets(months))
        args.inventory.write_text(json.dumps(receipt, indent=2) + '\n')
    if args.download:
        days = PLAN['pilot_marks'] if args.pilot_only else targets(months)
        download(days, args.raw, args.workers)
    if args.out:
        result = collect(args.root, months, args.raw)
        args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    elif not (args.download or args.inventory):
        parser.error('Укажите --download, --inventory или --out')


if __name__ == '__main__':
    main()
