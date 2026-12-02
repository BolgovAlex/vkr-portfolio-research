"""Сверка следующего завершенного закрытия со снимком цен NOCP."""

from argparse import ArgumentParser
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from urllib.parse import quote

from .nocp import URL, read_prices


HERE = Path(__file__).resolve().parent
NEXT = '2026-12-01'


def load(directory, ticker):
    receipt = json.loads((directory / f'{ticker}.json').read_bytes())
    if receipt['ticker'] != ticker or receipt['url'] != f'{URL}{quote(ticker, safe="")}/historical-nocp?timeframe=y1':
        raise ValueError(f'Некорректная квитанция: {ticker}')
    code, prices, _ = read_prices(directory / f'{ticker}.body', receipt)
    return code, prices, receipt['sha256']


def reconcile(previous, current):
    report_bytes = (HERE / 'nasdaq_result.json').read_bytes()
    report = json.loads(report_bytes)
    expected = set(report['daily_observations'])
    tickers = sorted(row['ticker'] for row in report['by_ticker'])
    if len(set(tickers)) != 150 or len(expected) != 230 or max(expected) != '2026-11-30':
        raise ValueError('Изменился исходный снимок NOCP')
    rows = StringIO(newline='')
    writer = csv.writer(rows, lineterminator='\n')
    writer.writerow(['date', 'ticker', 'returned_nocp_usd'])
    captured, missing, revised, removed, added = {}, [], [], [], []
    original_rows = 0
    observed = 0
    for ticker in tickers:
        _, before, old_sha = load(previous, ticker)
        code, after, new_sha = load(current, ticker)
        captured[ticker] = {'previous_body_sha256': old_sha, 'new_body_sha256': new_sha, 'provider_status': code}
        if NEXT in after:
            writer.writerow([NEXT, ticker, after[NEXT]])
            observed += 1
        else:
            missing.append(ticker)
        for day in sorted(expected):
            old_price, new_price = before.get(day), after.get(day)
            original_rows += old_price is not None
            if old_price is None and new_price is not None:
                added.append([ticker, day, str(new_price)])
            if old_price is not None and new_price is None:
                removed.append([ticker, day, str(old_price)])
            if old_price is not None and new_price is not None and old_price != new_price:
                revised.append([ticker, day, str(old_price), str(new_price)])
    if original_rows != report['observed_unique_prices']:
        raise ValueError('Не воспроизведено исходное число цен')
    result = {'session': NEXT, 'prior_report_sha256': sha256(report_bytes).hexdigest(),
              'target_tickers': len(tickers), 'observed_nocp': observed, 'missing_nocp': missing,
              'prior_observations': original_rows, 'prior_prices_revised': revised,
              'prior_prices_removed': removed, 'prior_prices_added': added, 'source_bodies': captured}
    return rows.getvalue(), json.dumps(result, indent=2) + '\n'


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('previous', 'current', 'output'):
        parser.add_argument(f'--{name}', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    values = reconcile(args.previous, args.current)
    for name, value in zip(('dec01_prices.csv', 'dec01_receipt.json'), values, strict=True):
        target = args.output / name
        if args.check:
            if target.read_text() != value:
                raise ValueError(f'Изменился итог: {name}')
        else:
            target.write_text(value)
