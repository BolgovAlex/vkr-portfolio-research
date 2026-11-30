"""Проверить, какие сведения о заявках есть в двух отчетах NYSE Arca по Rule 605."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
TYPES = {'11', '12', '13', '14', '15'}
SIZES = {'21', '22', '23', '24'}
CONTROLS = {'FI', 'SPY'}
COUNTS = ('covered_orders', 'covered_order_shares', 'cancelled_shares',
          'executed_at_receiving_center_shares', 'executed_elsewhere_shares')


def report(path, receipt):
    with path.open('rb') as stream:
        if (path.stat().st_size, file_digest(stream, 'sha256').hexdigest()) != (receipt['bytes'], receipt['sha256']):
            raise ValueError(f'Изменился оригинал {path.name}')
    month = receipt['month']
    expected = f'PARCAX{month}'
    if (path.name != f'{expected}.zip' or
            receipt['url'] != f'https://www.nyse.com/publicdocs/nyse/markets/nyse-arca/{expected}.zip'):
        raise ValueError(f'Неверный архив месяца {month}')
    keys, symbols = set(), set()
    types, sizes = Counter(), Counter()
    totals = Counter()
    samples = {symbol: Counter() for symbol in sorted(CONTROLS)}
    with ZipFile(path) as archive:
        member = f'{expected}.txt'
        if archive.namelist() != [member]:
            raise ValueError(f'Неверный состав архива {path.name}')
        with archive.open(member) as stream:
            for line, raw in enumerate(stream, 1):
                fields = raw.decode('ascii').rstrip('\r\n').split('|')
                if len(fields) != 26 or fields[:3] != ['P', 'PARCAX', month]:
                    raise ValueError(f'Неверный формат {member}:{line}')
                symbol, kind, size = fields[3:6]
                key = symbol, kind, size
                if not symbol or kind not in TYPES or size not in SIZES or key in keys:
                    raise ValueError(f'Неожиданный или повторный ключ {member}:{line}')
                keys.add(key)
                symbols.add(symbol)
                types[kind] += 1
                sizes[size] += 1
                shares = dict(zip(COUNTS, map(int, fields[6:11]), strict=True))
                if any(value < 0 for value in shares.values()):
                    raise ValueError(f'Отрицательное количество {member}:{line}')
                totals.update(shares)
                if symbol in samples:
                    samples[symbol].update(shares)
                    samples[symbol]['report_rows'] += 1
    if set(types) != TYPES or set(sizes) != SIZES or not all(samples.values()):
        raise ValueError(f'Неполный отчет {member}')
    return {'month': month, 'rows': len(keys), 'symbols': len(symbols), 'fields_per_row': 26,
            'rows_by_order_type': dict(sorted(types.items())), 'rows_by_order_size': dict(sorted(sizes.items())),
            'reported_totals': dict(totals), 'sample_monthly_totals': {symbol: dict(c) for symbol, c in samples.items()}}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    manifest = json.loads((HERE / 'sources.json').read_bytes())
    reports = [report(args.raw / name, data) for name, data in sorted(manifest['reports'].items())]
    if [record['month'] for record in reports] != ['202310', '202311']:
        raise ValueError('Проверка закреплена за октябрем и ноябрем 2023')
    result = {'reports': reports, 'auction_order_outcomes_observed_in_rule_605': 0, 'model_postings_added': 0}
    content = (json.dumps(result, ensure_ascii=False, indent=2) + '\n').encode()
    path = HERE / 'result.json'
    if args.check:
        if content != path.read_bytes():
            raise ValueError('Изменился итог проверки')
    else:
        path.write_bytes(content)
    print(f'{len(reports)} отчета, {sum(r["rows"] for r in reports)} агрегированных строк')


if __name__ == '__main__':
    main()
