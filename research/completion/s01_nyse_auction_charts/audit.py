"""Проверка публичного интерфейса аукционов NYSE на границах S01."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlencode

from research.completion.s01_48_source_admission import audit as source


HERE = Path(__file__).resolve().parent
API = 'https://www.nyse.com/api/auction-charts'
CONTROL = '2026-11-25'


def requests_for_boundaries():
    calendar = json.loads((source.HERE / 'price_calendar.json').read_text())['sessions_by_signal']
    edges = sorted({day for sessions in calendar.values() for day in (sessions[0], sessions[-1])})
    known = defaultdict(dict)
    with (source.HERE / 'trade_issue_rows.csv').open(newline='') as fp:
        for row in csv.DictReader(fp):
            volume = int(row['volume'])
            assert volume > 0
            previous = known[row['session']].setdefault(row['nyse_trade_symbol'], volume)
            assert volume == previous
    assert known.keys() <= set(edges)
    targets = {}
    for day in edges:
        volumes = known.get(day, {})
        symbol = min(volumes, key=lambda key: (-volumes[key], key)) if volumes else 'JPM'
        targets[day] = {'symbol': symbol, 'kind': 'known_primary_trade' if volumes else 'liquid_nyse_reference'}
    return targets


def audit(raw):
    targets = requests_for_boundaries()
    assert json.loads((raw / 'requests.json').read_text()) == targets
    targets[CONTROL] = {'symbol': 'JPM', 'kind': 'positive_recent_control'}
    status = json.loads((raw / 'download_status.json').read_text())
    by_day = {day: (http, count) for day, http, count in status}
    assert len(status) == len(by_day) and by_day.keys() == targets.keys()
    results = []
    for day, target in targets.items():
        symbol = target['symbol']
        params = urlencode({'symbol': symbol, 'tradeDate': date.fromisoformat(day).strftime('%m-%d-%Y'),
                            'auctionType': 'closing'})
        payload = (raw / f'{day}.json').read_bytes()
        rows = json.loads(payload, parse_float=Decimal)
        assert isinstance(rows, list) and by_day[day] == (200, len(rows))
        quantities, prices, mics, minutes = set(), set(), set(), []
        for row in rows:
            stamp = datetime.fromisoformat(row['tradeDate'])
            assert row['symbol'] == symbol and stamp.date().isoformat() == day
            assert row['quantity'] > 0 and row['price'] > 0
            quantities.add(row['quantity'])
            prices.add(row['price'])
            mics.add(row['mic'])
            minutes.append(stamp)
        assert minutes == sorted(set(minutes))
        if rows:
            quantity, = quantities
            price, = prices
            mic, = mics
        else:
            quantity = price = mic = ''
        results.append({
            'session': day, 'symbol': symbol, 'probe': target['kind'], 'http_status': by_day[day][0],
            'response_rows': len(rows), 'mic_if_present': mic, 'chart_quantity_if_present': quantity,
            'chart_price_if_present': str(price), 'url': f'{API}?{params}',
            'bytes': len(payload), 'sha256': sha256(payload).hexdigest(),
        })
    control = results[-1]
    assert control['session'] == CONTROL and control['response_rows'] > 0 and control['mic_if_present'] == 'XNYS'
    history = results[:-1]
    return results, {
        'captured_utc_date': '2026-11-27',
        'boundary_dates_sampled': len(history),
        'nonempty_boundary_responses': sum(row['response_rows'] > 0 for row in history),
        'boundary_tests_with_known_primary_trade': sum(row['probe'] == 'known_primary_trade' for row in history),
        'known_primary_trade_returning_empty_chart': sum(
            row['probe'] == 'known_primary_trade' and row['response_rows'] == 0 for row in history),
        'positive_control': control,
        'known_trades_archived_sha256': sha256((source.HERE / 'trade_issue_rows.csv').read_bytes()).hexdigest(),
        'frozen_calendar_sha256': sha256((source.HERE / 'price_calendar.json').read_bytes()).hexdigest(),
        'portfolio_or_forecast_outcomes_read': False,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    rows, overview = audit(args.raw)
    outputs = {
        'by_boundary.csv': source.panel.monthly_paths.csv_text(rows),
        'evidence.json': json.dumps(overview, ensure_ascii=False, indent=2) + '\n',
    }
    for name, text in outputs.items():
        path = HERE / name
        if args.check:
            if path.read_text() != text:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(text)
    print({field: value for field, value in overview.items() if 'sha256' not in field})


if __name__ == '__main__':
    main()
