"""Classify legal predecessor continuity and check benchmark Yahoo transitions."""

import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from research.mop_dynamic_policy.monthly_rank_tape import verify as archive


HERE = Path(__file__).resolve().parent
EVENTS = HERE / 'events.json'
RANKS = HERE.parent / 'transfer_ranks_2019/result.json'


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def transition_prices(snapshot, events):
    with TemporaryDirectory(prefix='vkr-identity-2019-') as working, duckdb.connect() as connection:
        directory = Path(working)
        sources = archive.verify_members(snapshot, directory)
        paths = directory / Path(archive.PRICES).name
        connection.read_parquet(str(paths)).create_view('prices')
        quotes = {}
        for ticker, event in events.items():
            first, second = event['old_close'], event['first_new_close']
            rows = connection.execute('''
                SELECT CAST(date AS VARCHAR), close, adj_close FROM prices
                WHERE source='yahoo' AND ticker = ? AND date IN (?::DATE, ?::DATE)
                ORDER BY date
            ''', [ticker, first, second]).fetchall()
            if len(rows) != 2 or min(value for _, close, adj in rows for value in (close, adj)) <= 0:
                raise ValueError(f'Не сходятся котировки с обеих сторон перехода: {ticker}')
            (_, old_close, old_adjusted), (_, new_close, new_adjusted) = rows
            ratio = float(event['common_shares_per_old_share'])
            cash = float(event['cash_exchange_usd']) + float(event['separate_dividend_usd'])
            regular = (new_close * ratio + cash) / old_close - 1
            adjusted = new_adjusted / old_adjusted - 1
            quotes[ticker] = {
                'quotes': rows, 'cash_and_close_return_bps': 10000 * regular,
                'adjusted_close_return_bps': 10000 * adjusted, 'difference_bps': 10000 * (adjusted - regular),
            }
    return quotes, sources


def calculate(snapshot):
    events, ranks = read_json(EVENTS), read_json(RANKS)
    quotes, sources = transition_prices(snapshot, events)
    all_counts = Counter()
    separate = {}
    for item in ranks['historical_identity']['exception_keys']:
        if item['status'] != 'different_cusip':
            continue
        ticker = item['ticker']
        event = events[ticker]
        if (item['requested_id'] != event['current']
                or {row['security_id'] for row in item['source_rows']} != {event['old']}
                or event['common_shares_per_old_share'] != '1' or event['cash_exchange_usd'] != '0'):
            raise ValueError(f'Несовместимые реквизиты перехода {ticker}')
        before = item['session'] < event['first_new_close']
        evidence_grade = 'predecessor_before_transition' if before else 'stale_old_id_after_transition'
        counters = separate.setdefault(ticker, Counter())
        counters[evidence_grade] += item['count']
        all_counts[evidence_grade] += item['count']
    totals = ranks['historical_identity']['totals']
    if sum(all_counts.values()) != totals['different_cusip'] or set(separate) != set(events):
        raise ValueError('Датированные выписки не покрыли найденные несовпадения')
    if abs(quotes['WEC']['difference_bps']) > .1:
        raise ValueError('Контроль эквивалента цены с дивидендом WEC не сошелся в 0,1 б.п.')
    return {
        'inputs': sources | {'snapshot': archive.digest(snapshot), 'ranks': archive.digest(RANKS),
                             'events': archive.digest(EVENTS), 'protocol': archive.digest(HERE / 'PROTOCOL.md'),
                             'run': archive.digest(Path(__file__))},
        'strict_identity_totals': totals, 'continuity_bridge_total': dict(all_counts),
        'transitions': {ticker: {**row, 'counts': dict(separate[ticker]), 'price_check': quotes[ticker]}
                        for ticker, row in events.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(args.snapshot), ensure_ascii=False, indent=2) + '\n'
    if not args.check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Проверка переходов идентичности разошлась с квитанцией\n')
    else:
        print('Три перехода идентичности и цены совпали')


if __name__ == '__main__':
    main()
