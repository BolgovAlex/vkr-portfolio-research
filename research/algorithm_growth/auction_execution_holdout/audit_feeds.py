"""Квитанция открытых данных об аукционе. Заявок клиентов в этих файлах нет."""

from argparse import ArgumentParser
from collections import Counter
import gzip
from hashlib import sha256
import json
from pathlib import Path


def audit_chart(path):
    raw = path.read_bytes()
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError(f'Ожидался JSON со строками аукциона: {path}')
    receipt = {'sha256': sha256(raw).hexdigest(), 'rows': len(rows), 'closing': None, 'rows_with_closing': 0}
    if rows:
        keys = {(row['symbol'], row['mic'], row['tradeDate'][:10]) for row in rows}
        stamps = [row['tradeDate'] for row in rows]
        if len(keys) != 1 or len(set(stamps)) != len(rows):
            raise ValueError(f'В ответе смешаны аукционы или повторяются минуты: {path}')
        last = max(rows, key=lambda row: row['tradeDate'])
        if last['quantity'] is not None and last['price'] is not None:
            receipt['closing'] = {key: last[key] for key in ('symbol', 'mic', 'tradeDate', 'quantity', 'price')}
            receipt['rows_with_closing'] = sum(row['quantity'] == last['quantity'] and row['price'] == last['price']
                                               for row in rows)
    return receipt


def audit_imbalances(path):
    counts = Counter()
    closing_symbols, bwa_first = set(), None
    before_cutoff = closing_rows = 0
    with gzip.open(path, 'rt', encoding='ascii') as source:
        for line in source:
            fields = line.rstrip('\r\n').split(',')
            message = fields[0]
            counts[message] += 1
            if message != '105' or fields[10] != 'C':
                continue
            timestamp, symbol = fields[2], fields[3]
            closing_rows += 1
            closing_symbols.add(symbol)
            before_cutoff += timestamp <= '15:45:00.000000000'
            if symbol == 'BWA' and (bwa_first is None or timestamp < bwa_first['time_et']):
                bwa_first = {'time_et': timestamp, 'paired': int(fields[6]),
                             'imbalance': int(fields[7]), 'side': fields[11]}
    if not closing_rows or set(counts) - {'3', '34', '105'}:
        raise ValueError(f'Файл не соответствует проверяемой ленте дисбалансов NYSE: {path}')
    file_hash = sha256()
    with path.open('rb') as compressed:
        for chunk in iter(lambda: compressed.read(1024 * 1024), b''):
            file_hash.update(chunk)
    return {
        'sha256': file_hash.hexdigest(), 'compressed_bytes': path.stat().st_size,
        'message_counts': dict(sorted(counts.items())),
        'closing_imbalance_rows': closing_rows, 'closing_imbalance_symbols': len(closing_symbols),
        'closing_imbalance_rows_by_1545_et': before_cutoff,
        'BWA_first_closing_imbalance': bwa_first,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--check', type=Path)
    args = parser.parse_args()
    receipt = {}
    for path in args.files:
        if path.name in receipt:
            parser.error(f'Повтор имени файла {path.name}')
        if path.suffix == '.json':
            receipt[path.name] = audit_chart(path)
        elif path.suffix == '.gz':
            receipt[path.name] = audit_imbalances(path)
        else:
            parser.error(f'Неизвестный формат {path}')
    if args.check and receipt != json.loads(args.check.read_text()):
        raise SystemExit('Квитанции не совпали')
    print(json.dumps(receipt, indent=2, sort_keys=True, ensure_ascii=False))


if __name__ == '__main__':
    main()
