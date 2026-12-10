"""Rebuild the 2019 valuation-only marks for CVET, LTHM and KTB."""

import argparse
from collections import Counter
import csv
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha1, sha256
from io import StringIO
import json
from pathlib import Path

from research.mop_dynamic_policy.transfer_residual_2019.run import input_tape
from tools.stage_close.s03 import file_info


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FUND_RECEIPT = HERE / 'fund_receipts.json'
BRIDGE_RECEIPT = HERE / 'bridge_receipts.json'
PINS = {
    FUND_RECEIPT: '5bae371fbda953e966ffebe26097238be295a7ca98d41e7db31985ef9ef47086',
    BRIDGE_RECEIPT: 'd5803e1644ae4a8375ee8d261908c0d0168aff3ca4bcb6502b4e393e35aca1f9',
}
FUNDS = {'ITOT': 239724, 'IWB': 239707}
TARGETS = {
    'CVET': ('22304C100', 'US22304C1009', '20190208'),
    'LTHM': ('53814L108', 'US53814L1089', '20190304'),
    'KTB': ('50050N103', 'US50050N1037', '20190523'),
}
EXPECTED = {'CVET': 226, 'LTHM': 211, 'KTB': 154}
BRIDGES = {
    'KTB': ('Nasdaq', 'archive_nominal_close'),
    'LTHM': ('Yahoo ALTM', 'successor_close_reconstructed'),
}
ALTM_RATIO = Decimal('2.406')
ALTM_RATIO_URL = 'https://www.sec.gov/Archives/edgar/data/1977303/000114036124000579/ny20017659x1_8k12b.htm'
FUND_COLUMNS = ('cusip', 'ticker', 'issueName', 'isin', 'assetClass', 'currencyCode',
                'unitsHeld', 'unitPrice', 'localFxRate')
CSV_COLUMNS = ('date', 'security_id', 'symbol', 'nominal_close_usd', 'source',
               'source_grade', 'purpose', 'execution_allowed')


def keyed(rows, key):
    result = {}
    for row in rows:
        value = key(row)
        if value in result:
            raise ValueError(f'Повтор ключа {value}')
        result[value] = row
    return result


def money(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount <= 0:
        raise ValueError(f'Ожидалось положительное конечное число, получено {value}')
    return amount


def iso_day(day):
    return datetime.strptime(day, '%Y%m%d').date().isoformat()


def read_verified(path, checksum, size=None):
    data = path.read_bytes()
    if sha256(data).hexdigest() != checksum or (size is not None and len(data) != size):
        raise ValueError(f'Отпечаток или размер {path.name} разошлись')
    return data


def discover_dates():
    tape, *_ = input_tape()
    calendar = [day.strftime('%Y%m%d') for day in sorted(tape[3])]
    if len(calendar) != 253 or calendar[-1] != '20191231':
        raise ValueError('Ожидался принятый календарь 2019')
    expected = {(symbol, day) for symbol, (_, _, ex) in TARGETS.items() for day in calendar if day >= ex}
    if Counter(symbol for symbol, _ in expected) != EXPECTED:
        raise ValueError('Изменилось множество дат после выделений')
    return expected


def fund_identity(fund):
    product = FUNDS[fund]
    return [product, str(product), fund, 'USD', 'USD']


def check_fund_row(row, symbol):
    cusip, isin, _ = TARGETS[symbol]
    if ((row['cusip'], row['isin'], row['ticker'], row['assetClass'], row['currencyCode'])
            != (cusip, isin, symbol, 'Equity', 'USD') or money(row['localFxRate']) != 1):
        raise ValueError(f'Идентификатор, класс или валюта {symbol} разошлись')
    money(row['unitsHeld'])
    return money(row['unitPrice'])


def fund_observation(observation, snapshot, fund, day, symbol):
    status = observation['status']
    if snapshot is None:
        if status != 'not_requested':
            raise ValueError(f'{fund} {day}: нет запроса для наблюдения {status}')
        return None
    if snapshot['status'] == 'wrong_date':
        if snapshot['as_of'] == day or status != 'wrong_date':
            raise ValueError(f'{fund} {day}: несогласованная причина отказа по дате')
        return None
    if (snapshot['status'] != 'correct_date_fund' or snapshot['as_of'] != day
            or snapshot['fund_identity'] != fund_identity(fund)):
        raise ValueError(f'{fund} {day}: неверный фонд или дата')
    if status == 'absent':
        return None
    if status != 'verified':
        raise ValueError(f'{fund} {day}: неизвестное состояние оценки {status}')
    row, = observation['rows']
    return check_fund_row(row, symbol)


def read_fund_marks(receipt, expected):
    snapshots = {(fund, day): source for fund, rows in receipt['snapshots'].items()
                 for day, source in keyed(rows, lambda row: row['date']).items()}
    for (fund, day), snapshot in snapshots.items():
        if (snapshot['fund'] != fund or snapshot['file'] != f'{fund}-{day}.json'
                or f'portfolioId={FUNDS[fund]}&' not in snapshot['url']
                or not snapshot['url'].endswith(f'&asOfDate={day}')
                or snapshot['size'] < 1 or len(snapshot['sha256']) != 64):
            raise ValueError(f'{fund} {day}: неверная квитанция источника')
    observations = keyed(receipt['rows'], lambda row: (row['symbol'], row['date']))
    if observations.keys() != expected:
        raise ValueError('Не совпадают ключи фонда и торговый календарь')
    accepted, rejected, differences = {}, {}, []
    for (symbol, day), row in observations.items():
        if row['cusip'] != TARGETS[symbol][0]:
            raise ValueError(f'{symbol} {day}: неверный CUSIP в паре поддержки')
        entries = {fund: fund_observation(row['observations'][fund], snapshots.get((fund, day)), fund, day, symbol)
                   for fund in FUNDS}
        present = [(fund, price) for fund, price in entries.items() if price is not None]
        if len(present) == 2 and present[0][1] != present[1][1]:
            differences.append({'symbol': symbol, 'date': iso_day(day),
                                **{fund: str(price) for fund, price in present}})
        if present:
            fund, price = present[0]
            if row['chosen'] != fund or money(row['nominal_price']) != price:
                raise ValueError(f'{symbol} {day}: приоритет фонда или цена разошлись')
            accepted[symbol, day] = (price, fund, 'dated_fund_unit_price')
        else:
            if row['chosen'] is not None or row['nominal_price'] is not None:
                raise ValueError(f'{symbol} {day}: неподтвержденная цена была принята')
            rejected[symbol, day] = {fund: item['status'] for fund, item in row['observations'].items()}
    return accepted, rejected, differences, observations, snapshots


def check_historical_marks(sources, accepted):
    compared = {}
    for symbol, close_column in (('CVET', 'Close'), ('LTHM', 'nominal_close_usd')):
        source = sources[symbol]
        raw = read_verified(ROOT / source['file'], source['sha256'], source['size'])
        published = keyed(
            (row for row in csv.DictReader(StringIO(raw.decode()))
             if symbol == 'CVET' or row['security_id'] == 'CUSIP.53814L108'),
            lambda row: row['date'].replace('-', ''),
        )
        shared = [day for day in published if (symbol, day) in accepted]
        mismatches = [{'date': iso_day(day), 'fund': str(accepted[symbol, day][0]),
                       'prior': published[day][close_column]}
                      for day in shared if accepted[symbol, day][0] != money(published[day][close_column])]
        compared[symbol] = {'shared_keys': len(shared), 'differences': mismatches}
    return compared


def archive_quote(symbol, day, row):
    if symbol == 'KTB':
        actual = datetime.strptime(row['date'], '%m/%d/%Y').strftime('%Y%m%d')
        close, low, high = (money(row[field].removeprefix('$').replace(',', '')) for field in ('close', 'low', 'high'))
        volume = int(row['volume'].replace(',', ''))
    else:
        actual = row['Date'].replace('-', '')
        close, low, high = (money(row[field]) for field in ('Close', 'Low', 'High'))
        volume = int(row['Volume'])
    if day != actual or not low <= close <= high or volume <= 0:
        raise ValueError(f'{symbol} {day}: дата или диапазон архивной цены разошлись')
    if symbol == 'LTHM':
        close = (close * ALTM_RATIO).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return close


def verify_bridges(archive, funds, uncovered, expected):
    if (archive['sources']['fund']['sha256'] != PINS[FUND_RECEIPT]
            or Decimal(archive['sources']['LTHM']['exchange_ratio']) != ALTM_RATIO
            or archive['sources']['LTHM']['exchange_source'] != ALTM_RATIO_URL):
        raise ValueError('Связь архива с фондовой лентой или коэффициент ALTM расходятся')
    extra, support = {}, {}
    for symbol, (source, grade) in BRIDGES.items():
        rows = keyed(archive['all_rows'][symbol], lambda row: row['date'])
        dates = {day for ticker, day in expected if ticker == symbol}
        if rows.keys() != dates:
            raise ValueError(f'{symbol}: архив не охватывает все даты ленты')
        matches, differences, additions = 0, [], []
        for day in sorted(dates):
            row = rows[day]
            value = archive_quote(symbol, day, row['source_row'])
            if (row['ticker'], row['cusip'], money(row['candidate_close'])) != (symbol, TARGETS[symbol][0], value):
                raise ValueError(f'{symbol} {day}: расхождение исходной записи и квитанции')
            key = (symbol, day)
            if key in funds:
                fund_price, fund, _ = funds[key]
                if money(row['fund_price']) != fund_price or row['fund'] != fund:
                    raise ValueError(f'{symbol} {day}: фондовая цена в сверке разошлась')
                if value != fund_price:
                    differences.append({'date': iso_day(day), 'archive': str(value), 'fund': str(fund_price)})
                else:
                    matches += 1
            elif key in uncovered:
                if row['fund_price'] is not None or row['fund'] is not None:
                    raise ValueError(f'{symbol} {day}: неподтвержденная фондовая ссылка')
                additions.append((key, (value, source, grade)))
            else:
                raise ValueError(f'{symbol} {day}: нет решения по фондовой цене')
        if matches and not differences:
            extra.update(additions)
        support[symbol] = {'shared_matches': matches, 'differences': differences,
                           'added': len(additions) if matches and not differences else 0}
    return extra, support


def check_raw_funds(directory, snapshots, observations):
    for (fund, day), snapshot in snapshots.items():
        payload = json.loads(read_verified(directory / snapshot['file'], snapshot['sha256'], snapshot['size']),
                             parse_float=Decimal)
        data = payload['componentsByNameMap']['holdings']['containersByNameMap']['all']['dataPointsByNameMap']
        as_of = str(data['asOfDate']['value'])
        if as_of != snapshot['as_of']:
            raise ValueError(f'{fund} {day}: дата состава разошлась с сохраненной')
        if snapshot['status'] == 'wrong_date':
            continue
        scope = payload['pageScopeData']
        if [payload['productId'], scope['portfolioId'], scope['ticker'], payload['currencyCode'],
                scope['currencyCode']] != fund_identity(fund):
            raise ValueError(f'{fund} {day}: сырой ответ относится к другому фонду')
        values = {field: data[field]['value'] for field in FUND_COLUMNS}
        if (data['unitPrice']['label'] != 'Price' or data['unitsHeld']['label'] != 'Quantity'
                or any(len(column) != snapshot['positions'] for column in values.values())):
            raise ValueError(f'{fund} {day}: schema/length исходного ответа разошлись')
        for symbol, (cusip, _, ex) in TARGETS.items():
            if day < ex:
                continue
            saved = observations[symbol, day]['observations'][fund]
            rows = [{field: str(column[i]) if isinstance(column[i], Decimal) else column[i]
                     for field, column in values.items()}
                    for i, (code, ticker) in enumerate(zip(values['cusip'], values['ticker'], strict=True))
                    if code == cusip or ticker == symbol]
            if rows != saved.get('rows', []):
                raise ValueError(f'{fund} {day}: исходные строки {symbol} разошлись')


def check_raw_archives(directory, archive):
    for symbol, source in BRIDGES.items():
        receipt = archive['sources'][symbol]
        payload = read_verified(directory / receipt['file'], receipt['sha256'], receipt['bytes'])
        if symbol == 'KTB':
            raw = json.loads(payload)
            info = raw['data']
            table = info['tradesTable']
            if (raw['status']['rCode'] != 200 or info['symbol'] != symbol or table['headers']['close'] != 'Close/Last'
                    or len(table['rows']) != info['totalRecords']):
                raise ValueError('Сырой ряд Nasdaq расходится с условиями сверки')
            rows = keyed(table['rows'], lambda row: datetime.strptime(row['date'], '%m/%d/%Y').strftime('%Y%m%d'))
        else:
            blob = b'blob ' + str(len(payload)).encode() + b'\0' + payload
            if sha1(blob).hexdigest() != receipt['git_blob_sha1']:
                raise ValueError('SHA-1 объекта ALTM расходится')
            rows = keyed(csv.DictReader(StringIO(payload.decode())), lambda row: row['Date'].replace('-', ''))
        for evidence in archive['all_rows'][symbol]:
            if rows[evidence['date']] != evidence['source_row']:
                raise ValueError(f'{source[0]}: исходная строка {evidence["date"]} разошлась')


def calculate(raw_dir=None):
    fund, archive = (json.loads(read_verified(path, checksum)) for path, checksum in PINS.items())
    expected = discover_dates()
    marks, uncovered, differences, observations, snapshots = read_fund_marks(fund, expected)
    historical = check_historical_marks(fund['prior_M03_sources'], marks)
    extra, archive_support = verify_bridges(archive, marks, uncovered, expected)
    if raw_dir is not None:
        check_raw_funds(raw_dir, snapshots, observations)
        check_raw_archives(raw_dir, archive)
    complete = {**marks, **extra}
    support = {}
    for symbol in TARGETS:
        from_fund = Counter(source for (ticker, _), (_, source, _) in marks.items() if ticker == symbol)
        support[symbol] = {'required': EXPECTED[symbol], 'by_fund': dict(from_fund),
                           'fund_total': sum(from_fund.values()),
                           'bridge': sum(ticker == symbol for ticker, _ in extra),
                           'missing': sum(ticker == symbol for ticker, _ in expected - complete.keys())}
    rows = [(iso_day(day), 'CUSIP.' + TARGETS[symbol][0], symbol, f'{price:.2f}', source, grade,
             'valuation_only', 'false')
            for (symbol, day), (price, source, grade) in sorted(complete.items(), key=lambda item: item[0][::-1])]
    if any(Decimal(row[3]) != complete[row[2], row[0].replace('-', '')][0] for row in rows):
        raise ValueError('Формат цены потерял исходную точность')
    result = {
        'inputs': [file_info(path) for path in (HERE / 'PROTOCOL.md', Path(__file__), *PINS)],
        'scope': 'valuation_only',
        'required_count': len(expected), 'fund_count': len(marks), 'bridge_count': len(extra),
        'total_marks': len(rows), 'support': support,
        'compared_fund_pairs': sum(all(item['status'] == 'verified' for item in row['observations'].values())
                                   for row in observations.values()),
        'fund_pair_differences': differences, 'prior_comparison': historical, 'archive_comparison': archive_support,
        'unfunded': [{'symbol': symbol, 'date': iso_day(day), 'observations': reasons,
                      'archive_admitted': (symbol, day) in extra}
                     for (symbol, day), reasons in uncovered.items()],
        'uncovered': [{'symbol': symbol, 'date': iso_day(day)} for symbol, day in sorted(expected - complete.keys())],
    }
    return result, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--raw-dir', type=Path, help='Directory containing the frozen responses')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true', help='Regenerate the JSON receipt and valuation CSV')
    args = parser.parse_args()
    result, rows = calculate(args.raw_dir)
    payload = json.dumps(result, indent=2, ensure_ascii=False) + '\n'
    output = StringIO(newline='')
    table = csv.writer(output, lineterminator='\n')
    table.writerow(CSV_COLUMNS)
    table.writerows(rows)
    for file, content in ((HERE / 'result.json', payload), (HERE / 'marks.csv', output.getvalue())):
        if args.write:
            file.write_text(content, encoding='utf-8')
        elif file.read_text(encoding='utf-8') != content:
            parser.exit(1, f'Воспроизводимая копия {file.name} разошлась\n')
    print(f'Совпали оценки удержаний: {result["total_marks"]}/{result["required_count"]}')


if __name__ == '__main__':
    main()
