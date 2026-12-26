"""Минимальные ценовые наборы и цена очередей получения котировок"""

import argparse
import csv
import json
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r52.results.sol_4.certificates import adverse_losses, best_margin_at_count, margin, minimum_keys
from research.hq_reviews.r52.results.sol_4.claims import ANALYSIS_BAND, ANALYSIS_OPEN, prepare_claims
from research.hq_reviews.r52.results.sol_4.inputs import BASE, SCOPE, Sources, Stop, require
from research.hq_reviews.r52.results.sol_4.priorities import analyze_priorities
from research.hq_reviews.r52.results.sol_4.queue_source import freeze_queues


FROZEN_QUEUE_SHA = '66f6bf53dd08f87b7a41725edec3dabcfea75d24345f310fc62867d7364aeaf9'
FROZEN_QUEUE_COMMIT = '1013571a74d6516551fae1cb3ecdf6bdb7ae9322'
MIN_FIELDS = ('mode', 'claim', 'family', 'model', 'pair', 'known_micro', 'initial_sign', 'status', 'minimum_prices',
              'price_keys', 'symbols', 'margin_micro', 'best_previous_margin_micro', 'scope')
TRADE_FIELDS = ('key', 'symbol', 'claim', 'model', 'pair', 'h_turnover_micro', 'b_turnover_micro', 'm_turnover_micro',
                'max_turnover_micro', 'coefficient_micro_per_cent', 'initial_sign', 'open_adverse_micro',
                'band20_adverse_micro', 'scope')
LIMITS = {
    'base_commit': BASE, 'scope': SCOPE, 'submission': 'STOP', 'strict_transition': 'STOP', 's09_m2': 'STOP',
    'frozen_queue_commit': FROZEN_QUEUE_COMMIT, 'queues_sha256': FROZEN_QUEUE_SHA,
    'market_execution': 'UNKNOWN', 'market_depth': 'UNKNOWN', 'actual_credit': 'UNKNOWN',
    'actual_spendable_cash': 'UNKNOWN', 'event_completeness': 'UNKNOWN', 'slots_not_granted': 72,
    'market_requests': 0, 'new_observations': 0,
}


def write_csv(out, name, fields, rows):
    with (out / name).open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def write_status(out, **details):
    (out / 'status.json').write_text(json.dumps({**LIMITS, **details}, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def minimum_rows(prices, claims, modes):
    rows = []
    for mode, status in modes.items():
        for name, claim in claims.items():
            row = {field: claim[field] for field in ('family', 'model', 'pair', 'known_micro')}
            row.update(mode=mode, claim=name, initial_sign=claim['sign'], status=status, minimum_prices='', price_keys='',
                       symbols='', margin_micro='', best_previous_margin_micro='', scope=SCOPE)
            if status != 'OK':
                rows.append(row)
                continue
            keys = minimum_keys(claim, prices, mode)
            if keys is None:
                rows.append({**row, 'status': 'NO_STRICT_SIGN'})
                continue
            size = len(keys)
            now = margin(claim, prices, mode, keys)
            last = best_margin_at_count(claim, prices, mode, size - 1) if size else None
            require(now is not None and now > 0 and (last is None or last <= 0),
                    'certificate fails strictness or minimality', {'mode': mode, 'claim': name})
            rows.append({**row, 'status': 'PROVED', 'minimum_prices': size, 'price_keys': ' '.join(keys),
                         'symbols': ' '.join(prices[key]['symbol'] for key in keys), 'margin_micro': now,
                         'best_previous_margin_micro': (last if last is not None else 'NEG_INF') if size else 'NOT_APPLICABLE'})
    return rows


def trade_rows(metrics, prices, claims, modes):
    rows = []
    band_ok = modes[ANALYSIS_BAND] == 'OK'
    for name, claim in claims.items():
        if claim['family'] != 'ACTIVE':
            continue
        open_losses = adverse_losses(claim, prices, ANALYSIS_OPEN)
        band_losses = adverse_losses(claim, prices, ANALYSIS_BAND) if band_ok else {}
        for key, quote in sorted(metrics.items()):
            open_loss = open_losses[key]
            booked = quote['trade_micro_by_book']
            rows.append({'key': key, 'symbol': quote['symbol'], 'claim': name, 'model': claim['model'], 'pair': claim['pair'],
                         'h_turnover_micro': booked['H'], 'b_turnover_micro': booked['B'], 'm_turnover_micro': booked['M'],
                         'max_turnover_micro': quote['TURNOVER'], 'coefficient_micro_per_cent': claim['coefficients'][key],
                         'initial_sign': claim['sign'], 'open_adverse_micro': 'UNBOUNDED' if open_loss is None else open_loss,
                         'band20_adverse_micro': band_losses[key] if band_ok else 'INCOMPATIBLE', 'scope': SCOPE})
    return rows


def run_all(sources, out):
    metrics, queues = freeze_queues(sources, out)
    manifest = json.loads((out / 'queue_manifest.json').read_text(encoding='utf-8'))
    require(manifest['queues_sha256'] == FROZEN_QUEUE_SHA, 'quote order differs from frozen commit', {'path': 'queues.csv'})
    prices, claims, modes, rights, excluded = prepare_claims(sources, metrics)
    minima = minimum_rows(prices, claims, modes)
    trades = trade_rows(metrics, prices, claims, modes)
    tables = {'minimum_sets.csv': (MIN_FIELDS, minima), 'trades.csv': (TRADE_FIELDS, trades),
              **analyze_priorities(prices, claims, queues, modes)}
    for name, (fields, rows) in tables.items():
        write_csv(out, name, fields, rows)
    write_status(out, status='PASS' if not excluded else 'PARTIAL', modes=modes, incompatible_band_keys=excluded,
                 price_keys=len(prices), fixed_right_keys=len(rights), active_claims=6, main_claims=5, queues=len(queues))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)

    sources = Sources(args.repository)
    exit_status = 0
    try:
        run_all(sources, args.out)
    except ValueError as error:
        key = error.key if isinstance(error, Stop) else {}
        write_status(args.out, status='STOP', reason=str(error), first_key=key)
        exit_status = 2
    write_csv(args.out, 'input_hashes.csv', ('path', 'sha256'),
              [{'path': path, 'sha256': digest} for path, digest in sorted(sources.hashes.items())])
    return exit_status


if __name__ == '__main__':
    sys.exit(main())
