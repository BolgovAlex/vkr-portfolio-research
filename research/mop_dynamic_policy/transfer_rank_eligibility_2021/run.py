"""Require 60 historical monthly intervals before ordering the August 2021 basket."""

import argparse
from datetime import date
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
from tempfile import TemporaryDirectory

import duckdb

from research.mop_dynamic_policy.transfer_ranks_2021 import run as baseline


HERE = Path(__file__).resolve().parent
CANDIDATES = HERE / 'candidates.json'
SIGNAL = date(2021, 8, 31)
VOLATILITY = 'volatility_63_annualized'
rank_tape = baseline.rank_tape


def history_screen(candidates, tickers, prices, boundaries):
    assessments = []
    for order, (row, ticker) in enumerate(zip(candidates, tickers, strict=True), start=1):
        available = [(day, ticker) in prices for day in boundaries]
        matched = sum(left and right for left, right in zip(available, available[1:]))
        assessments.append({**row, 'ticker': ticker, 'volatility_order': order, 'matched': matched,
                            'missing_price_sessions': [day for day, exists in zip(boundaries, available, strict=True)
                                                       if not exists]})
    return assessments


def identity_counts(diagnostic, row, added):
    unavailable = {(item['session'], item['requested_id']) for item in diagnostic['exception_keys']}
    full = sum(all((day, issue) not in unavailable for day in (start, end) for issue in row['ids'])
               for _, start, end in row['complete_intervals'])
    dates = sorted({day for _, start, end in row['complete_intervals'] for day in (start, end)})
    return {'fully_identified_intervals': full, 'added_boundary_coverage': {
        issue: {'unique_boundaries': len(dates),
                'exact': sum((day, issue) not in unavailable for day in dates)} for issue in added}}


def calculate(snapshot):
    calendar = rank_tape.execution_calendar()
    boundaries = [session for _, session in calendar if session < SIGNAL][-61:]
    if len(boundaries) != 61 or boundaries != sorted(set(boundaries)):
        raise ValueError('Ожидалась 61 граница, строго раньше 31.08.2021')
    preflight = json.loads(CANDIDATES.read_text(encoding='utf-8'))
    reference = baseline.HERE / 'result.json'
    published = json.loads(reference.read_text(encoding='utf-8'))['signals'][str(SIGNAL)]
    candidates = preflight['candidates']
    original = preflight['baseline_basket_in_volatility_order']
    ids = sorted(row['security_id'] for row in candidates)
    if (preflight['signal_date'] != str(SIGNAL) or len(ids) != len(set(ids))
            or candidates != sorted(candidates, key=lambda row: (row[VOLATILITY], row['security_id']))
            or original != [row['security_id'] for row in candidates[:16]] or sorted(original) != published['ids']):
        raise ValueError('Расходится сигнал, порядок кандидатов или исходная корзина')
    with TemporaryDirectory(prefix='vkr-rank-eligibility-') as work, duckdb.connect() as connection:
        directory = Path(work)
        receipts = rank_tape.verify_members(snapshot, directory)
        mapped, prices = rank_tape.prepare_prices(connection, directory, {SIGNAL: ids}, calendar)
        otis_price = prices.pop(baseline.OTIS_WHEN_ISSUED)
        names = dict(zip(ids, mapped[SIGNAL], strict=True))
        assessments = history_screen(candidates, [names[row['security_id']] for row in candidates], prices, boundaries)
        passed = [row for row in assessments if row['matched'] == baseline.INTERVALS]
        selected = sorted(row['security_id'] for row in passed[:16])
        if len(selected) != 16:
            raise ValueError('Меньше 16 кандидатов с полной историей')
        ranks = baseline.scenarios(SIGNAL, selected, [names[issue] for issue in selected], prices, calendar)
        if not ranks['full_60']:
            raise ValueError('Проверка индивидуальной истории не дала полного совместного окна')
        result = {str(SIGNAL): ranks}
        identity = baseline.identity_audit(connection, result, calendar)
    added, removed = sorted(set(selected) - set(original)), sorted(set(original) - set(selected))
    canonical = json.dumps({str(SIGNAL): selected}, sort_keys=True, separators=(',', ':')).encode()
    return {
        'signals': result, 'basket_sha256': sha256(canonical).hexdigest(),
        'snapshot_sha256': rank_tape.digest(snapshot), 'candidates_sha256': rank_tape.digest(CANDIDATES),
        'input_sha256': receipts | {'baseline_ranks': rank_tape.digest(reference),
                                    'baseline_code': rank_tape.digest(Path(baseline.__file__)),
                                    'rank_code': rank_tape.digest(Path(rank_tape.__file__)),
                                    'protocol': rank_tape.digest(HERE / 'PROTOCOL.md'),
                                    'code': rank_tape.digest(Path(__file__))},
        'runtime': {'python': python_version(), **{name: version(name) for name in ('duckdb', 'numpy', 'scipy')}},
        'screen': {'before': len(candidates), 'after': len(passed), 'candidates': assessments,
                   'added': added, 'removed': removed, 'unchanged': len(set(original) & set(selected)),
                   'excluded_otis_price': {'session': baseline.OTIS_WHEN_ISSUED[0], 'adj_close': otis_price}},
        'historical_identity': identity | identity_counts(identity, ranks, added),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    content = json.dumps(calculate(args.snapshot), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Допуск по совместным рангам расходится с result.json\n')
        print('Допуск 60 интервалов, состав и матрица 31.08.2021 совпали')
    else:
        args.output.write_text(content, encoding='utf-8')


if __name__ == '__main__':
    main()
