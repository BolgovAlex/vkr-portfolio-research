"""Rebuild synchronous monthly ranks from the frozen S02 archive for S09 baskets."""

import argparse
import csv
import hashlib
import json
import shutil
from collections import defaultdict
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import duckdb
import numpy as np
from scipy.stats import rankdata


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
S02 = ROOT / 'research/stage_close/s02'
BASKETS = ROOT / 'research/stages/s09/conditional_path_2020/weights.csv'
CALENDAR = 'data/long_history/market/sessions.csv'
ROSTER = 'research/stage_close/s02/local/eligibility.parquet'
PRICES = '.research_work/long_history/prices/johnbrick_prices.parquet'
NONTRADE = '.research_work/long_history/universe/source/johnbrick_no_trade_days.csv'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_members(snapshot, destination):
    manifest = json.loads((S02 / 'build_manifest.json').read_text(encoding='utf-8'))
    expected = manifest['input_hashes'] | manifest['outputs']
    observed = {CALENDAR: digest(ROOT / CALENDAR)}
    with ZipFile(snapshot) as archive:
        for member in (ROSTER, PRICES, NONTRADE):
            target = destination / Path(member).name
            with archive.open(member) as content, target.open('wb') as stream:
                shutil.copyfileobj(content, stream)
            observed[member] = digest(target)
    mismatches = [name for name, sha256 in observed.items() if expected.get(name) != sha256]
    if mismatches:
        raise ValueError(f'Входы расходятся с манифестом S02: {mismatches}')
    return observed


def execution_calendar():
    with (ROOT / CALENDAR).open(encoding='utf-8', newline='') as stream:
        sessions = list(csv.DictReader(stream))
    return [(date.fromisoformat(row['date']), date.fromisoformat(next_row['date']))
            for row, next_row in zip(sessions, sessions[1:]) if row['is_month_end'] == 'True']


def basket_schedule():
    names = defaultdict(set)
    with BASKETS.open(encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            if row['case'] == 'cash':
                signal, security_id = date.fromisoformat(row['signal_date']), row['security_id']
                if security_id in names[signal]:
                    raise ValueError(f'Повтор выпуска {security_id} на сигнале {signal}')
                names[signal].add(security_id)
    if len(names) != 12 or any(len(ids) != 16 for ids in names.values()):
        raise ValueError('Ожидались 12 сигналов по 16 выпусков')
    return {signal: sorted(ids) for signal, ids in sorted(names.items())}


def prepare_prices(connection, directory, schedule, calendar):
    connection.read_parquet(str(directory / Path(ROSTER).name)).create_view('roster')
    connection.read_parquet(str(directory / Path(PRICES).name)).create_view('prices')
    connection.read_csv(str(directory / Path(NONTRADE).name)).create_view('nontrade')
    mapped = {}
    for signal, ids in schedule.items():
        names = connection.execute('''
            SELECT security_id, provider_ticker FROM roster
            WHERE CAST(signal_date AS DATE) = ? AND analytical_eligible
                  AND security_id IN (SELECT unnest(?::VARCHAR[])) ORDER BY 1
        ''', [signal, ids]).fetchall()
        tickers = [ticker for _, ticker in names]
        if [security_id for security_id, _ in names] != ids or len(set(tickers)) != len(tickers):
            raise ValueError(f'Недостаточный или неоднозначный допуск S02 на {signal}')
        mapped[signal] = tickers
    sources = json.loads((S02 / 'protocol.json').read_text(encoding='utf-8'))['candidate_price_sources']
    days = [session for _, session in calendar if session < max(schedule)]
    tickers = sorted(set.union(*(set(items) for items in mapped.values())))
    rows = connection.execute('''
        SELECT CAST(p.date AS DATE) AS bar_date, p.ticker, p.adj_close
        FROM prices AS p
        WHERE p.date >= ? AND p.date <= ?
          AND CAST(p.date AS DATE) IN (SELECT unnest(?::DATE[]))
          AND p.ticker IN (SELECT unnest(?::VARCHAR[]))
          AND p.source IN (SELECT unnest(?::VARCHAR[]))
          AND isfinite(p.close) AND p.close > 0 AND isfinite(p.adj_close) AND p.adj_close > 0
          AND NOT EXISTS (
              SELECT 1 FROM nontrade AS n
              WHERE n.ticker = p.ticker AND CAST(n.date AS DATE) = CAST(p.date AS DATE)
          )
    ''', [days[0], days[-1], days, tickers, sources]).fetchall()
    prices = {(day, ticker): value for day, ticker, value in rows}
    if len(prices) != len(rows):
        raise ValueError('Несколько цен для одного тикера и дня')
    return mapped, prices


def scenario_rows(signal, tickers, prices, calendar):
    scheduled = [row for row in calendar if row[1] < signal]
    if len(scheduled) < 61:
        raise ValueError(f'Меньше 60 интервалов к {signal}')
    intervals = [(day, entry, end) for (day, entry), (_, end) in zip(scheduled[-61:-1], scheduled[-60:])]
    complete, incomplete, realized = [], [], []
    for day, entry, end in intervals:
        start = np.array([prices.get((entry, ticker), np.nan) for ticker in tickers])
        finish = np.array([prices.get((end, ticker), np.nan) for ticker in tickers])
        if np.isfinite(start).all() and np.isfinite(finish).all():
            complete.append((day, entry, end))
            realized.append(finish / start - 1)
        else:
            incomplete.append((day, entry, end))
    if not realized:
        raise ValueError(f'Нет совместных ценовых интервалов к {signal}')
    returns = np.array(realized)
    ranks = (rankdata(returns, axis=0, method='average') - 0.5) / len(realized)
    return {
        'matched': len(complete),
        'complete_intervals': complete,
        'incomplete_intervals': incomplete,
        'common_declines_at_least_four_at_five_percent': int(((returns <= -0.05).sum(axis=1) >= 4).sum()),
        'min_return': round(float(returns.min()), 11),
        'min_rank': round(float(ranks.min()), 11),
        'probability_per_row': 1 / len(realized),
        'ranks': ranks.tolist(),
    }


def calculate(snapshot):
    schedule, calendar = basket_schedule(), execution_calendar()
    with TemporaryDirectory(prefix='vkr-monthly-ranks-') as temp, duckdb.connect() as connection:
        directory = Path(temp)
        receipts = verify_members(snapshot, directory)
        mapped, prices = prepare_prices(connection, directory, schedule, calendar)
    return {
        'input_sha256': receipts | {'weights.csv': digest(BASKETS), 'protocol': digest(HERE / 'PROTOCOL.md')},
        'signals': {str(signal): {'ids': ids, 'tickers': mapped[signal],
                                 **scenario_rows(signal, mapped[signal], prices, calendar)}
                    for signal, ids in schedule.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(args.snapshot), ensure_ascii=False, indent=2, default=str) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Набор месячных рангов расходится с result.json\n')
        print('Общие месячные ранги для 12 сигналов совпали')
    else:
        print(content, end='')


if __name__ == '__main__':
    main()
