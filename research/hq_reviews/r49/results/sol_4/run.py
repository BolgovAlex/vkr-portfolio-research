"""Дневной источник, условные исполнения D0 и оценка отказов к D4"""

import argparse
import csv
import json
import sys
from pathlib import Path

# При запуске Python -I по пути добавить корень для импорта собственного пакета
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r49.results.sol_4.inputs import (BASE, CALENDARS, CASES, DAYS, MODELS, SCOPE, Sources,
                                                          canonical_digest, prepare, require)
from research.hq_reviews.r49.results.sol_4.market_core import market as read_market
from research.hq_reviews.r49.results.sol_4.refusals import analyze_refusals


PACKET_FIELDS = ('case', 't', 'price_count', 'event_coverage_count', 'new_ex_count', 'packet_sha256', 'market_status', 'scope')
FILL_FIELDS = ('case', 'model', 't', 'security_id', 'side', 'requested_signed_qty', 'filled_signed_qty',
               'limit_cents', 'mark_cents', 'required_exit', 'reason', 'scope')
DEAL_FIELDS = ('case', 'model', 't', 'filled_buys', 'filled_sells', 'refusals', 'refused_required_exit',
               'debit_micro', 'proceeds_micro', 'fees_micro', 'scope')
LATE_FIELDS = ('case', 'model', 't', 'evaluation_t', 'security_id', 'side', 'required_exit',
               'first_touch_t', 'first_touch_cents', 'd0_refusal_micro', 'late_refusal_micro',
               'd0_outcome', 'late_outcome', 'auction_access', 'scope')
AMOUNTS = ('debit', 'proceeds', 'fees')
LIMITS = {
    'base_commit': BASE, 'scope': SCOPE, 'submission': 'STOP', 'strict_transition': 'STOP', 's09_m2': 'STOP',
    'market_admission': 'NOT_GRANTED', 'market_requests': 0, 'new_observations': 0, 'slots_not_granted': 72,
    'actual_auction_availability': 'UNKNOWN', 'actual_execution': 'UNKNOWN',
    'actual_credit': 'UNKNOWN', 'actual_spendable_cash': 'UNKNOWN', 'market_event_completeness': 'UNKNOWN',
}


def market(seed, case, t, load_day, mode):
    """Совместимый интерфейс для общей сборки R49"""
    return read_market(seed, case, t, load_day, mode)


def strict_stop():
    def deny_read(case, t):
        raise ValueError(f'STRICT requested a packet: {case}/{t}')

    result = market(None, 'MARK', 0, deny_read, 'STRICT')
    require((result.get('status'), result.get('reason'), result.get('reads')) == ('STOP', 'FE_NONSESSION', 0),
            'STRICT did not stop before reading', 'FE_NONSESSION')
    return result


def verify_artificial_path(seed, packets, case):
    ids = sorted(seed['price_keys'])
    opening_marks = packets[0]['day']['marks']
    for t, packet in enumerate(packets[1:], 1):
        expected = {sid: opening_marks[sid] + (17 * i + 11 * t) % 41 - 20 for i, sid in enumerate(ids)}
        require(packet['day']['marks'] == expected, 'daily marks differ from the artificial path', f'{case}/D{t}')


def apply_market(seed, tape, examples):
    packets = {}
    requested = []

    def load_day(case, t):
        requested.append((case, t))
        return tape[case][t]

    for case in CASES:
        case_packets = []
        for t in DAYS:
            start = len(requested)
            packet = market(seed, case, t, load_day, 'NEXT_CLOSE')
            require(requested[start:] == [(case, t)] and (packet['status'], packet['reads']) == ('OK', 1),
                    'unexpected source access', f'{case}/D{t}')
            case_packets.append(packet)
            for model, deal in packet['deals'].items():
                if t == 0:
                    expected = examples[case][model]
                    require(all(deal[field] == expected[field] for field in ('fills', *AMOUNTS)),
                            'D0 differs from the admitted synthetic handoff', f'{case}/{model}/D0')
                else:
                    require(not deal['fills'] and all(deal[field] == 0 for field in AMOUNTS),
                            'trade flow after D0', f'{case}/{model}/D{t}')
        verify_artificial_path(seed, case_packets, case)
        packets[case] = case_packets
    return packets


def execution_tables(seed, packets):
    days, fills, totals = [], [], []
    for case in CASES:
        for t, packet in enumerate(packets[case]):
            day = packet['day']
            days.append(dict(case=case, t=t, price_count=len(day['marks']), event_coverage_count=len(day['coverage']),
                             new_ex_count=sum(day['coverage'].values()), packet_sha256=canonical_digest(day),
                             market_status='UNKNOWN', scope=SCOPE))
            for model in MODELS:
                deal = packet['deals'][model]
                positions = seed['books'][model]['positions']
                current = deal['fills']
                buys = sum(q > 0 for q in current.values())
                sells = sum(q < 0 for q in current.values())
                refused = len(current) - buys - sells
                exits = sum(q == 0 and positions[sid]['exit'] for sid, q in current.items())
                totals.append(dict(case=case, model=model, t=t, filled_buys=buys, filled_sells=sells, refusals=refused,
                                   refused_required_exit=exits, **{f'{f}_micro': deal[f] for f in AMOUNTS}, scope=SCOPE))
                for sid, quantity in sorted(current.items()):
                    order = positions[sid]
                    fills.append(dict(case=case, model=model, t=t, security_id=sid,
                                      side='BUY' if order['change'] > 0 else 'SELL', requested_signed_qty=order['change'],
                                      filled_signed_qty=quantity, limit_cents=order['limit_cents'], mark_cents=day['marks'][sid],
                                      required_exit='YES' if order['exit'] else 'NO', reason=deal['reasons'][sid], scope=SCOPE))
    return {'packet_manifest.csv': (PACKET_FIELDS, days), 'fills.csv': (FILL_FIELDS, fills),
            'deal_totals.csv': (DEAL_FIELDS, totals)}


def late_changes(rows):
    return [{field: row[field] for field in LATE_FIELDS} for row in rows if row['late_changes_outcome'] == 1]


def write_csv(out, name, fields, rows):
    with (out / name).open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def write_json(out, name, value):
    (out / name).write_text(json.dumps(value, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def run_all(sources, out, strict):
    seed, tape, examples = prepare(sources)
    packets = apply_market(seed, tape, examples)
    executions = execution_tables(seed, packets)
    refusals = analyze_refusals(seed, packets)
    refusal_rows = refusals['refusals.csv'][1]
    changes = late_changes(refusal_rows)
    require(len(executions['fills.csv'][1]) == 205 and len(executions['deal_totals.csv'][1]) == 75,
            'unexpected execution or book-day coverage', 'R49')
    for name, (fields, rows) in {**executions, **refusals}.items():
        write_csv(out, name, fields, rows)
    write_csv(out, 'late_outcome_changes.csv', LATE_FIELDS, changes)
    stats = {'status': 'PASS', 'strict': strict, 'day_reads': len(executions['packet_manifest.csv'][1]),
             'd0_tickets': len(executions['fills.csv'][1]), 'book_day_packets': len(executions['deal_totals.csv'][1]),
             'calendars': list(CALENDARS), 'prepared_d0_book_cases_matched': len(CASES) * len(MODELS),
             'refused_orders': len(refusal_rows), 'late_outcome_changes': len(changes)}
    write_json(out, 'status.json', {**LIMITS, **stats})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--strict', action='store_true', help='вернуть остановку до чтения ленты')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    sources = Sources(args.repository)
    exit_status = 0
    try:
        strict = strict_stop()
        if args.strict:
            write_json(args.out, 'status.json', {**LIMITS, **strict, 'day_reads': 0})
        else:
            run_all(sources, args.out, strict)
    except ValueError as error:
        write_json(args.out, 'status.json', {**LIMITS, 'status': 'STOP', 'reason': str(error)})
        exit_status = 2
    write_csv(args.out, 'input_hashes.csv', ('path', 'sha256'),
              [{'path': path, 'sha256': digest} for path, digest in sorted(sources.hashes.items())])
    return exit_status


if __name__ == '__main__':
    sys.exit(main())
