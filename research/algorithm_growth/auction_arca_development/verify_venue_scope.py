"""Сверка площадки закрытия с датированным справочником канала Arca."""

from argparse import ArgumentParser
import csv
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
CTA_URL = 'https://ftp.nyse.com/cts_summary_files/CTA.Summary.EODSUM.20210104.csv'
CTA_SHA256 = '58ea22713f294aefbc9209faeb5d693487b99c528719d2ecb8394e96379f9647'
CHART_URL = ('https://api.nasdaq.com/api/quote/{symbol}/chart'
             '?assetclass={kind}&fromdate=2021-01-04&todate=2021-01-05')


def digest(path):
    checksum = sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(chunk)
    return checksum.hexdigest()


def market_directory(path, symbols):
    directory = {}
    with gzip.open(path, 'rt', encoding='ascii') as stream:
        for line in stream:
            if not line.startswith('3,'):
                continue
            _, sequence, symbol, market, _, listing, instrument, *_ = line.rstrip().split(',')
            if symbol not in symbols:
                continue
            row = {'message_sequence': int(sequence), 'source_market_id': market,
                   'listing_exchange_code': listing, 'security_type': instrument}
            if symbol in directory and directory[symbol] != row:
                raise ValueError(f'Неоднозначная строка справочника для {symbol}')
            directory[symbol] = row
    if directory.keys() != symbols:
        raise ValueError('Биржевой справочник неполон для выбранных сделок')
    return directory


def chart_receipt(directory, symbol, instrument):
    kind = 'etf' if instrument == 'E' else 'stocks'
    filename = f"{symbol}-{'etf-' if kind == 'etf' else ''}20210104.json"
    path = directory / filename
    body = json.loads(path.read_text())
    status = body['status']['rCode']
    close = None
    if status == 200:
        data = body['data']
        if data['symbol'] != symbol:
            raise ValueError(f'В графике {symbol} указан другой тикер')
        closes = [Decimal(bar['z']['close']) for bar in data['chart']
                  if bar['z']['dateTime'] == '1/4/2021']
        if len(closes) != 1 or not closes[0].is_finite() or closes[0] <= 0:
            raise ValueError(f'Нет однозначного закрытия 04.01.2021 для {symbol}')
        close = closes[0]
    return close, {'file': filename, 'url': CHART_URL.format(symbol=symbol, kind=kind),
                   'sha256': digest(path), 'application_status': status,
                   'exchange': body['data'].get('exchange') if status == 200 else None}


def audit(arca, cta, charts):
    base = json.loads((HERE / 'verification.json').read_text())
    source = base['download']
    if arca.stat().st_size != source['bytes'] or digest(arca) != source['sha256']:
        raise ValueError('Файл Arca отличается от опубликованной выборки')
    if digest(cta) != CTA_SHA256:
        raise ValueError('Файл CTA отличается от зафиксированной сессии')
    assets = {item['symbol']: item['events'][0]
              for item in base['replay']['positive_by_symbol'] if item['crosses'] == 1}
    if len(assets) != base['replay']['counts']['positive_closing_crosses_after_correction']:
        raise ValueError('В выборке ожидалась одна положительная сделка на символ')

    directory = market_directory(arca, assets.keys())
    matches = dict.fromkeys(assets, 0)
    with cta.open(newline='', encoding='ascii') as stream:
        next(stream)
        if next(csv.reader(stream))[3] != 'Symbol':
            raise ValueError('Неизвестная схема сводки CTA')
        for row in csv.reader(stream):
            if len(row) > 3 and row[3] in matches:
                matches[row[3]] += 1

    rows = []
    for symbol, event in assets.items():
        mapping = directory[symbol]
        chart, receipt = chart_receipt(charts, symbol, mapping['security_type'])
        arca_price = Decimal(event['price'])
        rows.append({
            'symbol': symbol, **mapping, 'cross_id': event['cross_id'],
            'arca_auction_price_usd': str(arca_price), 'arca_auction_shares': event['volume'],
            'cta_exact_symbol_rows': matches[symbol], 'nasdaq_chart': receipt,
            'nasdaq_chart_daily_close_usd': str(chart) if chart is not None else None,
            'arca_minus_chart_usd': str(arca_price - chart) if chart is not None else None,
        })
    return {
        'session': source['date'], 'channel': source['channel'],
        'arca_sha256': source['sha256'], 'cta': {'url': CTA_URL, 'sha256': CTA_SHA256},
        'arca_non_primary_crosses': sum(r['source_market_id'] == '3'
                                       and r['listing_exchange_code'] != 'P' for r in rows),
        'chart_pairs': sum(r['arca_minus_chart_usd'] is not None for r in rows),
        'chart_price_differences': sum(r['arca_minus_chart_usd'] is not None
                                       and Decimal(r['arca_minus_chart_usd']) != 0 for r in rows),
        'records': rows,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--arca', type=Path, required=True)
    parser.add_argument('--cta', type=Path, required=True)
    parser.add_argument('--charts', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.arca, args.cta, args.charts), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
