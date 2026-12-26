"""Подготовка перечня цен при закрытой границе R45"""

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from requirements import evaluate
from source import BASE, BOUNDARY, REQUEST, SIGNAL, read_inputs, require


REQUEST_FIELDS = ('security_id', 'signal', 'order_books', 'held_books', 'required_books', 'source_status', 'price_reads')
CONTEXT = {
    'base_commit': BASE, 'signal': SIGNAL, 'closed_boundary': BOUNDARY, 'scope': 'PREPARATION_ONLY', 'policy': 'STRICT',
    'allowed_new_observations': 0, 'price_reads': 0, 'event_coverage': 'UNKNOWN', 'source_status': 'NOT_REQUESTED',
    'next_limit_price': 'UNKNOWN', 'next_valuation_price': 'UNKNOWN', 'actual_execution': 'UNKNOWN', 'actual_depth': 'UNKNOWN',
    'cash_credit': 'UNKNOWN', 'spendable_cash': 'UNKNOWN', 'FE': 'STOP', 'transition': 'STOP', 'submission': 'STOP',
    'trading': 'STOP', 'authorization': 'NOT_GRANTED', 'annual_slots_granted': 0, 'annual_slots_total': 72,
    'r34_prior_price_exposure': 'PRESENT', 'third_decision_budget': 'EXHAUSTED',
    'new_optimization': 'NOT_RUN', 'new_trades': 'NOT_RUN', 'march_account': 'NOT_RUN', 'annual_path': 'NOT_RUN',
}


def price_contract(request, hashes):
    return {
        'scope': 'PREPARATION_ONLY', 'source_status': 'NOT_REQUESTED', 'price_reads': 0, 'market': request['market'],
        'assembly_sha': request['assembly'], 'request_sha256': hashes[REQUEST], 'signal': request['signal'],
        'closed_boundary': request['boundary'], 'authorization': request['authorization'], 'transition': request['transition'],
        'purpose': {
            'LIMIT_CHECK': {'books': 'order_books', 'price_type': 'APPROVED_PRIMARY_CLOSE_PRICE_FOR_LIMIT_CHECK',
                            'use': 'PRICE_CONDITION_ONLY'},
            'RESIDUAL_VALUATION': {'books': 'required_books', 'price_type': 'APPROVED_CLOSE_VALUATION_MARK',
                                   'quantity_if_refused': 'held', 'quantity_if_fully_executed': 'held + change'},
        },
        'source_version': ['approved_provider', 'source_dataset_version', 'schema_version', 'record_id',
                           'payload_sha256', 'approved_price_rule_version', 'approved_calendar_version'],
        'observation': ['security_id', 'approved_session', 'price_type', 'currency', 'unadjusted_per_share_price',
                        'exchange_event_time_with_offset', 'available_time_utc', 'correction_status'],
        'price_encoding': 'POSITIVE_INTEGER_CENTS_PER_SHARE_USD', 'precision': 'EXACT_OR_SEPARATELY_APPROVED_CONVERSION',
        'approved_session_timestamp': 'NOT_GRANTED', 'source_provider': 'NOT_REQUESTED',
        'reuse_rule': 'ONE_APPROVED_OBSERVATION_PER_SECURITY_AND_PURPOSE_FOR_ALL_DEPENDENT_BOOKS',
        'reuse_across_purposes': 'ONLY_IF_APPROVED_TYPES_TIMES_AND_BASIS_COINCIDE',
        'missing_or_conflicting_input': 'STOP_DEPENDENT_STEP',
        'missing_value_status': 'UNKNOWN', 'substitution': 'FORBIDDEN',
    }


def write_csv(path, rows, columns):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, values):
    path.write_text(json.dumps(values, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def main(root, output):
    output = Path(output)
    output.mkdir()
    try:
        request, kit, inputs, hashes = read_inputs(root)
        rows, counts = evaluate(**inputs, kit=kit)
        require(len(rows) == 19, 'incomplete request issue coverage')
    except ValueError as error:
        write_json(output / 'status.json', {**CONTEXT, 'status': 'STOP', 'reason': str(error), 'key': getattr(error, 'key', {})})
        return 2
    write_csv(output / 'requests.csv', rows, REQUEST_FIELDS)
    write_csv(output / 'input_hashes.csv', [{'path': path, 'sha256': value} for path, value in sorted(hashes.items())],
              ('path', 'sha256'))
    write_json(output / 'price_contract.json', price_contract(request, hashes))
    write_json(output / 'status.json', {**CONTEXT, 'status': 'OK', 'request_issues': len(rows), 'tickets': len(inputs['tickets']),
                                       'order_rows': len(inputs['limits']), 'hq_kit_entries': len(kit), 'book_counts': counts})
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT NEW_OUTPUT_DIRECTORY')
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
