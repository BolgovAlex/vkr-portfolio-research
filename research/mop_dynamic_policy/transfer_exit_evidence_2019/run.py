"""Audit CNMS activity on the remaining canonical off-roster sale dates."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from research.mop_dynamic_policy.transfer_exit_2019 import run as exit_audit
from research.mop_dynamic_policy.transfer_residual_2019 import run as residual
from tools.data_foundation.s04_status_coverage import volume_rows
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
EXIT_RESULT = exit_audit.HERE / 'result.json'
SNAPSHOT = HERE / 'cnms.json'
URL = 'https://cdn.finra.org/equity/regsho/daily/'


def target_quotes(targets, old):
    baseline = {(d, key): (price, refs) for d, key, price, refs in old['valuation_only_marks']}
    supplemental = {(row['date'], row['security_id']): row for row in load_json(residual.PRICE_EVIDENCE)['selected']}
    known = {(row['date'], row['security_id']) for row in targets}
    if len(known) != len(targets) or len(known) != 50:
        raise ValueError('Изменился набор возможных продаж')
    sources = {ref for key in known & baseline.keys() for ref in baseline[key][1]}
    quote_rows = {}
    for ref in sorted(sources):
        with (residual.previous.ROOT / ref).open(encoding='utf-8', newline='') as stream:
            quote_rows[ref] = {(row['date'], row['security_id']): row for row in csv.DictReader(stream)}
    qualities = {}
    for key in sorted(known):
        if key in baseline:
            close, sources_for_key = baseline[key]
            witnesses = [quote_rows[ref][key] for ref in sources_for_key]
            names = {row.get('ticker') or row.get('symbol') for row in witnesses}
            if (len(names) != 1 or None in names or len(witnesses) == 0
                    or any(Decimal(row['nominal_close_usd']) != Decimal(close) for row in witnesses)):
                raise ValueError(f'Расходится датированный номинал {key}')
            ticker, = names
            refs = sources_for_key
        else:
            witness = supplemental[key]
            ticker, close = witness['ticker'], witness['nasdaq_close_usd']
            refs = [str(residual.PRICE_EVIDENCE.relative_to(residual.previous.ROOT))]
        qualities[key] = (ticker, Decimal(close), refs)
    return qualities


def capture(raw_dir, targets):
    by_day = defaultdict(set)
    for (stamp, _), (ticker, _, _) in targets.items():
        by_day[stamp].add(ticker)
    snapshots = {}
    for stamp, tickers in sorted(by_day.items()):
        day = date.fromisoformat(stamp)
        name = f'CNMSshvol{day:%Y%m%d}.txt'
        raw = (raw_dir / name).read_bytes()
        found = volume_rows(raw, day, tickers)
        snapshots[stamp] = {'file': name, 'url': URL + name, 'bytes': len(raw), 'sha256': sha256(raw).hexdigest(),
                            'rows': {ticker: {'total_volume': found[ticker][0], 'reporting_facilities': found[ticker][1]}
                                     if ticker in found else None for ticker in sorted(tickers)}}
    return snapshots


def evaluate(targets, tape, admitted_marks, snapshots):
    marks, events, _, _, _, _, halts, trade, _, _ = tape
    required = {stamp for stamp, _ in targets}
    if set(snapshots) != required:
        raise ValueError('Снимки CNMS не охватывают точные даты')
    complete, unknown, diagnostics = set(), set(), []
    for (stamp, key), (ticker, value, refs) in targets.items():
        day = date.fromisoformat(stamp)
        item = snapshots[stamp]
        expected_file = f'CNMSshvol{day:%Y%m%d}.txt'
        if item['url'] != URL + expected_file or item['file'] != expected_file or len(item['sha256']) != 64:
            raise ValueError('Неверный файл торговой даты')
        prior = exit_audit.profile(tape, day, {key}, trade)[1]
        if prior.get(key) != ['positive_nominal_close', 'independent_positive_session_volume']:
            raise ValueError(f'Изменилась исходная причина открытого ключа {stamp}/{key}')
        mark_key = pd.Timestamp(day), key
        if Decimal(str(admitted_marks.at[mark_key, residual.previous.MARK])) != value or value <= 0:
            raise ValueError(f'Расходится оценка {stamp}/{key}')
        if admitted_marks.at[mark_key, 'quote_status'] != residual.previous.VALUATION_ONLY:
            raise ValueError(f'Цена вышла из слоя оценки {stamp}/{key}')
        hit = item['rows'][ticker]
        if hit is not None and hit['total_volume'] > 0 and hit['reporting_facilities']:
            complete.add((stamp, key))
        else:
            unknown.add((stamp, key))
        diagnostics.append({'date': stamp, 'security_id': key, 'ticker': ticker, 'valuation_close_usd': str(value),
                            'valuation_references': refs, 'finra': hit,
                            'current_trading_key': (day, key) in trade})
    if complete & unknown or complete | unknown != set(targets):
        raise ValueError('Сводка не покрыла исходные пары')
    return {
        'target_count': len(targets), 'nominal_valuation_count': len(targets),
        'volume_and_valuation_count': len(complete), 'still_without_positive_cnms': sorted(unknown),
        'positive_volume_by_ticker': dict(sorted(Counter(row['ticker'] for row in diagnostics
                                                         if (row['date'], row['security_id']) in complete).items())),
        'scope': 'coverage_only_existing_trade_keys_unchanged', 'by_key': diagnostics,
    }


def inputs():
    tape, _, _, old = residual.input_tape()
    targets = target_quotes(load_json(EXIT_RESULT)['remaining_wide_exits'], old)
    return tape, old, targets


def calculate(raw_dir=None):
    supplemented, old, targets = inputs()
    supplemented_marks, _, _, _, _, _, _, trade, _, _ = supplemented
    admitted, _ = residual.add_prices(supplemented_marks, trade, old, load_json(residual.PRICE_EVIDENCE))
    readiness = residual.readiness
    tape, _ = readiness.source_tape(readiness.FIRST, readiness.LAST, load_json(readiness.checks.RULE))
    if trade != tape[7]:
        raise ValueError('Слой оценок изменил исходные ключи торговли')
    snapshots = load_json(SNAPSHOT)
    if raw_dir is not None and capture(raw_dir, targets) != snapshots:
        raise ValueError('Выдержки не совпали с полными отчетами FINRA')
    return {'inputs': [file_info(path) for path in (EXIT_RESULT, residual.PRICE_EVIDENCE, residual.BASE,
                                                   SNAPSHOT, HERE / 'PROTOCOL.md', Path(__file__))],
            **evaluate(targets, tape, admitted, snapshots)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path)
    args = parser.parse_args()
    content = json.dumps(calculate(args.raw_dir), indent=2, ensure_ascii=False) + '\n'
    if not args.check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Сверка остаточных продаж с CNMS разошлась\n')
    else:
        print('50 ключей и их дневные объемы совпали с квитанцией')


if __name__ == '__main__':
    main()
