#!/usr/bin/env python3
"""Independently decode the retained 50-byte I messages and recheck the three slices."""
import csv
import hashlib
import io
import json
from pathlib import Path
import struct

HERE = Path(__file__).resolve().parent
FMT = struct.Struct('>cHH6sQQc8sIIIcc')


def main():
    report = json.loads((HERE / 'verification.json').read_text())
    payload = (HERE / 'events.csv').read_bytes()
    if hashlib.sha256(payload).hexdigest() != report['events']['sha256']:
        raise ValueError('events SHA mismatch')
    rows = list(csv.DictReader(io.StringIO(payload.decode('ascii'))))
    if len(rows) != report['events']['rows']:
        raise ValueError('events row count mismatch')
    by_symbol = {result['symbol']: [] for result in report['symbols']}
    for row in rows:
        typ, locate, _, time, paired, imbalance, side, sym, _, _, reference, cross, _ = FMT.unpack(bytes.fromhex(row['raw_50_bytes_hex']))
        parsed = (sym.decode('ascii').strip(), locate, int.from_bytes(time, 'big'), paired,
                  imbalance, side.decode('ascii'), reference)
        described = (row['symbol'], int(row['locate']), int(row['time_ns']), int(row['paired_shares']),
                     int(row['imbalance_shares']), row['direction'], int(row['reference_price_raw_1e4']))
        if typ != b'I' or cross != b'C' or parsed != described:
            raise ValueError('raw I and decoded row mismatch')
        by_symbol[parsed[0]].append(parsed)
    for result in report['symbols']:
        events = by_symbol[result['symbol']]
        q = result['q']['time_ns']
        if len(events) != result['count_i_before_q']:
            raise ValueError('symbol count mismatch')
        if any(e[1] != result['locate'] or e[2] >= q for e in events):
            raise ValueError('symbol, locate or Q cutoff mismatch')
        if any(events[i][2] > events[i + 1][2] for i in range(len(events) - 1)):
            raise ValueError('nonmonotone timestamp')
        for key, threshold in (('at_1555', 57300 * 10**9), ('at_155955', 57595 * 10**9), ('last_before_q', q - 1)):
            eligible = [event for event in events if event[2] <= threshold]
            expected = eligible[-1] if eligible else None
            actual = result[key]
            if expected is None:
                if actual is not None:
                    raise ValueError('expected missing slice')
                continue
            checked = (expected[2], expected[3], expected[4], expected[5], expected[6])
            recorded = (actual['time_ns'], actual['paired_shares'], actual['imbalance_shares'], actual['direction'], actual['reference_price_raw_1e4'])
            if checked != recorded:
                raise ValueError('slice mismatch')
            if actual['ns_before_q'] != q - expected[2]:
                raise ValueError('time-to-Q mismatch')
            if actual['reference_minus_q_price_raw_1e4'] != expected[6] - result['q']['price_raw_1e4']:
                raise ValueError('price delta mismatch')
            if actual['paired_minus_q_shares'] != expected[3] - result['q']['shares']:
                raise ValueError('shares delta mismatch')
    print('OK: {} raw I messages, three snapshots, deltas and CSV SHA-256'.format(len(rows)))


if __name__ == '__main__':
    main()
