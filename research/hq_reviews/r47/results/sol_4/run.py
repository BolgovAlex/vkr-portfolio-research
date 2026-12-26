"""Дневные пакеты, запрос 28.02 и чувствительность стоимости первого пакета"""

import argparse
import csv
import json
import sys
from pathlib import Path

# При запуске Python -I по пути добавить корень для импорта собственного пакета
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r47.results.sol_4.day_source import INDEX_NAME, PACKETS_NAME, build_packets, write_packets
from research.hq_reviews.r47.results.sol_4.inputs import (ARCHIVE, BASE, FILL_FIELDS, FILLS, FRAME_FIELDS, FRAMES,
                                                         NEXT_LABEL, ORDERS, ORDER_FIELDS, PREP_SIGNAL, PREPARATION,
                                                         RIGHTS, RIGHT_FIELDS, TICKETS, TICKET_FIELDS, Inputs, Stop,
                                                         frame_index, require)
from research.hq_reviews.r47.results.sol_4.price_room import analyze_prices
from research.hq_reviews.r47.results.sol_4.request import REQUEST_FIELDS, prepare_request


HASH_FIELDS = ('path', 'sha256')
STATUS = {
    'base_commit': BASE, 'scope': ARCHIVE, 'request_scope': PREPARATION, 'mode': 'STRICT',
    'transition': 'STOP', 'trading': 'STOP', 'submission': 'STOP', 'fe_strict': 'STOP',
    'market_completeness': 'UNKNOWN', 'archive_version_timeliness': 'UNKNOWN',
    'actual_credit': 'UNKNOWN', 'actual_available': 'UNKNOWN',
    'next_session': 'UNKNOWN', 'next_session_label': NEXT_LABEL, 'next_session_prices': 'UNKNOWN',
    'next_session_events': 'UNKNOWN', 'market_requests': 0, 'new_observations': 0, 'slots_not_granted': 72,
}


def write_table(out, name, fields, rows):
    with (out / name).open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def write_status(out, **details):
    (out / 'status.json').write_text(json.dumps({**STATUS, **details}, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def build(inputs, out):
    frames = frame_index(inputs.table(FRAMES, FRAME_FIELDS))
    packets = build_packets(inputs, frames)
    request_frame = frames[PREP_SIGNAL, NEXT_LABEL]
    request = prepare_request(inputs.table(TICKETS, TICKET_FIELDS), inputs.table(RIGHTS, RIGHT_FIELDS), request_frame)
    orders = inputs.table(ORDERS, ORDER_FIELDS)
    fills = inputs.table(FILLS, FILL_FIELDS)
    price_tables = analyze_prices(orders, fills)
    require(len(orders) == len(fills) == 67 and len(price_tables['price_room.csv'][1]) == 30,
            'unexpected archive packet coverage')

    write_packets(out / PACKETS_NAME, out / INDEX_NAME, packets)
    write_table(out, 'requests.csv', REQUEST_FIELDS, request)
    for name, (fields, rows) in price_tables.items():
        write_table(out, name, fields, rows)
    stats = {
        'archive_days': len(packets), 'archive_new_ex': sum(len(day['new_ex']) for day in packets),
        'archive_planned_payments': sum(len(day['planned_payments']) for day in packets),
        'payment_only_days': sum(bool(day['planned_payments']) and not day['new_ex'] for day in packets),
        'request_records': len(request), 'request_prices': sum(row['need_price'] == 'YES' for row in request),
        'request_events': sum(row['need_events'] == 'YES' for row in request),
        'request_old_rights': sum(int(row['old_right_count']) for row in request),
    }
    write_status(out, status='PASS', **stats)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    inputs = None
    status = 0
    try:
        inputs = Inputs(args.repository)
        build(inputs, args.out)
    except Stop as error:
        write_status(args.out, status='STOP', reason=str(error), first_key=error.key)
        status = 2
    hashes = {} if inputs is None else inputs.hashes
    write_table(args.out, 'input_hashes.csv', HASH_FIELDS,
                [{'path': path, 'sha256': digest} for path, digest in sorted(hashes.items())])
    return status


if __name__ == '__main__':
    sys.exit(main())
