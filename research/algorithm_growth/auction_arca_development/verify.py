#!/usr/bin/env python3
"""Verify the complete 2021-01-04 Arca channel 9 gzip, using TAQ spec v2.2b."""
import gzip
import json
import re
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation, localcontext

TARGETS = ('SPY', 'IWM', 'DIA', 'IVV', 'VOO')
TIME = re.compile(r'^\d\d:\d\d:\d\d\.\d{9}$')


def run(path):
    counts = Counter()
    mapped = set()
    trades = {}
    corrections = []
    with gzip.open(path, 'rt', encoding='ascii', newline='') as stream:
        for line in stream:
            counts['lines'] += 1
            if not line.endswith('\n'):
                raise ValueError(f"line {counts['lines']}: missing newline")
            kind, sep, _ = line.partition(',')
            if not sep:
                raise ValueError(f"line {counts['lines']}: invalid CSV record")
            if kind not in ('3', '111', '113'):
                continue
            fields = line.rstrip('\r\n').split(',')
            if kind == '3':
                if len(fields) < 3:
                    raise ValueError('short symbol mapping')
                if fields[2] in TARGETS:
                    mapped.add(fields[2])
                continue
            expected = 9 if kind == '111' else 7
            if len(fields) != expected or not TIME.fullmatch(fields[2]):
                raise ValueError(f"line {counts['lines']}: invalid {kind} record")
            symbol, cross_id = fields[3], fields[5]
            if not symbol or not cross_id.isdecimal():
                raise ValueError(f"line {counts['lines']}: invalid symbol or cross ID")
            key = (symbol, cross_id)
            if kind == '111':
                counts['cross_111'] += 1
                if key in trades:
                    raise ValueError(f'duplicate CrossID for symbol: {key}')
                price = Decimal(fields[6])
                volume = int(fields[7])
                if not price.is_finite() or price <= 0 or volume < 0:
                    raise ValueError(f'invalid cross price or volume: {key}')
                trades[key] = {'time': fields[2], 'price': price, 'initial_volume': volume,
                               'volume': volume, 'type': fields[8], 'corrections': 0}
                if fields[8] == '6':
                    counts['closing_111_6'] += 1
            else:
                counts['corrections_113'] += 1
                volume = int(fields[6])
                if volume < 0:
                    raise ValueError(f'invalid corrected volume: {key}')
                original = trades.get(key)
                if original is None:
                    counts['corrections_unmatched'] += 1
                    corrections.append({'symbol': symbol, 'cross_id': cross_id, 'time': fields[2],
                                        'corrected_volume': volume, 'matched': False})
                else:
                    old = original['volume']
                    original['volume'] = volume
                    original['corrections'] += 1
                    corrections.append({'symbol': symbol, 'cross_id': cross_id, 'time': fields[2],
                                        'previous_volume': old, 'corrected_volume': volume,
                                        'cross_type': original['type'], 'matched': True})
    closing = [(symbol, cid, t) for (symbol, cid), t in trades.items() if t['type'] == '6']
    positive = [(symbol, cid, t) for symbol, cid, t in closing if t['volume'] > 0]
    grouped = {}
    for symbol, cid, t in positive:
        row = grouped.setdefault(symbol, {'symbol': symbol, 'crosses': 0, 'volume': 0,
                                           'notional': Decimal(0), 'events': []})
        row['crosses'] += 1
        row['volume'] += t['volume']
        row['notional'] += t['price'] * t['volume']
        row['events'].append({'cross_id': cid, 'time': t['time'], 'price': str(t['price']),
                              'volume': t['volume'], 'initial_volume': t['initial_volume'],
                              'corrections': t['corrections']})
    all_volume = sum(row['volume'] for row in grouped.values())
    all_notional = sum((row['notional'] for row in grouped.values()), Decimal(0))
    for row in grouped.values():
        row['notional'] = str(row['notional'])
    selected = sorted(s for s in TARGETS if s in grouped)
    fallback = [] if selected else sorted(grouped)[:5]
    target_status = {s: {'mapping_in_channel': s in mapped, 'positive_closing_cross': s in grouped}
                     for s in TARGETS}
    return {'source': {'file': path, 'date': '2021-01-04', 'market': 'NYSE Arca', 'channel': 9,
                       'complete_gzip_and_newline_read': True,
                       'spec': 'https://www.nyse.com/publicdocs/nyse/data/TAQ_XDP_Products_Client_Spec_v2.2b.pdf'},
            'counts': {'lines': counts['lines'], 'cross_111': counts['cross_111'],
                       'closing_111_6': counts['closing_111_6'], 'corrections_113': counts['corrections_113'],
                       'corrections_unmatched': counts['corrections_unmatched'],
                       'positive_closing_crosses_after_correction': len(positive),
                       'positive_symbols_after_correction': len(grouped)},
            'positive_closing_totals': {'volume_shares': all_volume, 'notional_usd': str(all_notional)},
            'targets': target_status,
            'selection_rule': 'positive target symbols; if none, first five lexicographically sorted positive symbols in this channel and day',
            'selection': selected or fallback, 'selection_is_fallback': bool(fallback),
            'positive_by_symbol': [grouped[s] for s in sorted(grouped)],
            'corrections': corrections,
            'interpretation': 'closing auction bulk reported volume, not an individual order or proof of a MOC fill'}


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('usage: python3 verify.py /private/tmp/vkr-arca-20210104/sample.gz')
    try:
        with localcontext() as ctx:
            ctx.prec = 50
            result = run(sys.argv[1])
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    except (OSError, EOFError, ValueError, InvalidOperation) as exc:
        sys.exit(f'verification failed: {type(exc).__name__}: {exc}')
