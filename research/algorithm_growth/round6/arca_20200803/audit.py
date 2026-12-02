#!/usr/bin/env python3
"""Read NYSE Arca TAQ XDP channels for one S09 date and seven documented symbols."""
import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
DATE = '2020-08-03'
TARGETS = {
    'AMG': 'CUSIP.008252108', 'CCL': 'CUSIP.143658300', 'CHD': 'CUSIP.171340102',
    'EXPE': 'CUSIP.30212P303', 'GRMN': 'CUSIP.H2906T109',
    'NKTR': 'CUSIP.640268108', 'TRIP': 'CUSIP.896945201',
}
FILES = {
    9: (373475466, '7b2565fa281a5e0cfa0acb98af9552b7323380b02598bfb9d0956e49bb74489d'),
    10: (401461491, '23258250425ba2cb14b9ed3aad46d9c1757dae028b4a8a0ca435a2fa96f93180'),
    11: (411228024, '0ec07643023a3a1159660eec63ec56bd271a7c4fd2b3136c0845a4edda13b6ee'),
}
DIRECTORY = 'https://ftp.nyse.com/Historical%20Data%20Samples/TAQ%20NYSE%20ARCA%20INTEGRATED%20FEED/'


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def state_before_close(states):
    halt = None
    session = None
    halt_origin = None
    session_origin = None
    for row in states:
        if row['time'] >= '16:00:00':
            break
        kind, condition = row['security_status'], row['halt_condition']
        if kind in ('P', 'E', 'O', 'L', 'X'):
            session = kind
            session_origin = row
            if condition == '~':
                halt, halt_origin = False, row
            elif condition:
                halt, halt_origin = True, row
        elif kind in ('3', '4', '6'):
            halt, halt_origin = True, row
        elif kind == '5':
            halt, halt_origin = False, row
    return {'session': session, 'halted': halt, 'session_origin': session_origin,
            'halt_state_origin': halt_origin}


def read_file(channel, input_dir):
    path = input_dir / f'arca_{channel}.gz'
    size, expected_sha = FILES[channel]
    if path.stat().st_size != size:
        raise ValueError(f'{path.name}: incomplete size {path.stat().st_size}')
    sha = digest(path)
    if sha != expected_sha:
        raise ValueError(f'{path.name}: SHA-256 differs')
    counts = Counter()
    mappings = defaultdict(list)
    all_mapped_symbols = set()
    status = defaultdict(list)
    candidates = defaultdict(list)
    cancelled = defaultdict(dict)
    other = defaultdict(Counter)
    records = 0
    last_sequence = -1
    backwards_sequence = 0
    gap_events = 0
    missing_sequence_numbers = 0
    first_gaps = []
    with gzip.open(path, 'rt', encoding='ascii', newline='') as stream:
        for line in stream:
            records += 1
            fields = line.rstrip('\r\n').split(',')
            if len(fields) < 3:
                raise ValueError(f'short record channel={channel} line={records}')
            typ = fields[0]
            counts[typ] += 1
            try:
                seq = int(fields[1])
            except ValueError as exc:
                raise ValueError(f'bad sequence channel={channel} line={records}') from exc
            if seq < last_sequence:
                backwards_sequence += 1
            elif last_sequence >= 0 and seq > last_sequence + 1:
                gap_events += 1
                missing_sequence_numbers += seq - last_sequence - 1
                if len(first_gaps) < 5:
                    first_gaps.append({"line": records, "previous": last_sequence, "current": seq})
            last_sequence = seq
            if typ == '3':
                symbol = fields[2]
                all_mapped_symbols.add(symbol)
                if symbol in TARGETS:
                    mappings[symbol].append({'line': records, 'raw': line.strip()})
                continue
            if len(fields) < 5:
                continue
            symbol = fields[3]
            if symbol not in TARGETS:
                continue
            other[symbol][typ] += 1
            if typ == '34':
                if len(fields) < 14:
                    raise ValueError(f'short status {channel}/{records}')
                status[symbol].append({'line': records, 'raw': line.strip(), 'time': fields[2],
                                       'security_status': fields[5], 'halt_condition': fields[6],
                                       'market_state': fields[13]})
            elif typ == '112':
                if len(fields) < 6:
                    raise ValueError(f'short cancel {channel}/{records}')
                cancelled[symbol][fields[5]] = {'line': records, 'raw': line.strip()}
            elif typ in ('103', '110') and '15:59:00' <= fields[2] < '16:00:00':
                trade_index, price_index, qty_index, flag_index = ((6, 7, 8, 9) if typ == '103' else (5, 6, 7, 8))
                if len(fields) <= flag_index:
                    raise ValueError(f'short trade {channel}/{records}')
                if fields[flag_index] != '1':
                    other[symbol]['near_close_nonprintable'] += 1
                    continue
                if not fields[trade_index] or not fields[price_index] or not fields[qty_index]:
                    raise ValueError(f'incomplete printable trade {channel}/{records}')
                candidates[symbol].append({'line': records, 'raw': line.strip(), 'time': fields[2],
                    'msg_type': typ, 'trade_id': fields[trade_index], 'price': fields[price_index],
                    'shares': fields[qty_index], 'printable': fields[flag_index]})
    # gzip iteration completed, including gzip trailer and CRC
    if digest(path) != sha:
        raise ValueError(f'{path.name} changed while reading')
    result = {}
    for symbol in TARGETS:
        trades = candidates[symbol]
        kept = [row for row in trades if row['trade_id'] not in cancelled[symbol]]
        kept.sort(key=lambda row: (row['time'], row['line']))
        states = sorted(status[symbol], key=lambda row: (row['time'], row['line']))
        before = [row for row in states if row['time'] < '16:00:00']
        after = [row for row in states if row['time'] >= '16:00:00']
        result[symbol] = {
            'mapping': mappings[symbol], 'status_messages': states,
            'last_status_before_1600': before[-1] if before else None,
            'state_just_before_1600': state_before_close(states),
            'first_status_at_or_after_1600': after[0] if after else None,
            'last_minute_printed_events': len(trades), 'cancelled_printed_events': len(trades)-len(kept),
            'last_minute_uncancelled_examples': kept[-3:],
            'cancel_messages_all_day': len(cancelled[symbol]), 'counts_by_message_type': dict(sorted(other[symbol].items())),
        }
    return {'channel': channel, 'file': path.name, 'bytes': path.stat().st_size, 'sha256': sha,
            'url': DIRECTORY + f'EQY_US_ARCA_IBF_{channel}_20200803.gz',
            'source_format': 'NYSE TAQ XDP Integrated, CSV gzip', 'records': records,
            'unique_mapped_symbols': len(all_mapped_symbols),
            'get_probe_headers': f'get_{channel}.headers',
            'gzip_crc_and_eof_verified': True, 'sequence_backwards_count': backwards_sequence,
            'sequence_gap_events': gap_events, 'sequence_missing_values': missing_sequence_numbers,
            'first_sequence_gaps': first_gaps,
            'sequence_note': 'Missing channel sequence numbers are recorded; omitted control messages versus data loss was not established',
            'message_type_counts': dict(sorted(counts.items())), 'symbols': result}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input-dir', required=True, type=Path)
    p.add_argument('--check', action='store_true')
    args = p.parse_args()
    channels = [read_file(channel, args.input_dir) for channel in sorted(FILES)]
    result = {
        'date': DATE, 'scope': 'Only public Arca channels 9, 10, 11; this is not Nasdaq listing-market data',
        'target_selection': 'Four prior CrossStats-matched keys plus five keys from the fewest-strict-gap window; overlap is two',
        'targets': TARGETS,
        'contract_admission': {'source_kind': None, 'sell_reference_supported': False,
            'observation': 'venue_execution_diagnostic_only',
            'reason': '103/110 lack sale-condition fields; Arca is not the Nasdaq listing market and these rows do not identify the strategy order'},
        'mapping_provenance': 'research/algorithm_growth/round6/published_exit_auction/late_crossstats.json and round6 documented dated CUSIP matches',
        'method': 'Type 103 and 110 printable=1 in [15:59:00,16:00:00), exclude all subsequent type 112 with the same symbol/trade ID. Types 103 and 110 do not include sale condition, so no regular-sale classification is asserted.',
        'status_interpretation': 'Raw 34 fields and session markers are shown; SSR events are not halt transitions. This is Arca venue data, not Nasdaq primary status or proof of a strategy order. Gap causes are unresolved, so no complete upstream coverage is asserted.',
        'time_interpretation': 'Eastern clock inferred from observed market-state transitions at 04:00 and 09:30, not independently established by the cited CSV specification',
        'specification': 'https://www.nyse.com/publicdocs/nyse/data/TAQ_XDP_Products_Client_Spec_v2.2a.pdf',
        'script_sha256': digest(Path(__file__)),
        'channels': channels,
    }
    payload = (json.dumps(result, indent=2, ensure_ascii=False) + '\n').encode()
    if args.check:
        if (ROOT / 'result.json').read_bytes() != payload:
            raise ValueError('result.json differs')
        print('result.json matches', file=sys.stderr)
    else:
        sys.stdout.buffer.write(payload)


if __name__ == '__main__':
    try:
        main()
    except (OSError, EOFError, ValueError) as error:
        print(f'audit failed: {error}', file=sys.stderr)
        raise SystemExit(1)
