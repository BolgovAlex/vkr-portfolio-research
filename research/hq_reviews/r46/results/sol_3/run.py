#!/usr/bin/env python3
"""Резерв, расчет по продажам и сохранение прав на тестовых распределениях R46"""

import csv
import hashlib
import io
import re
import sys
from dataclasses import dataclass
from pathlib import Path


KIT = 'research/hq_reviews/r46/inputs/kit.csv'
READY = 'research/hq_reviews/r46/inputs/readiness.csv'
SLICES = 'research/hq_reviews/r46/inputs/slices.csv'
PACKETS = 'research/hq_reviews/r45/results/sol_1/output/packets.csv'
RIGHTS = 'research/hq_reviews/r45/results/sol_3/output/rights.csv'
PINS = {
    KIT: '2c2e533467408dd558494bbaaa6097d1c224e9fcd433d5ca48b0998f76f252dd',
    READY: '31b1793a85bf166130692542d65db886260319d6d2b5a667535672200b963062',
    SLICES: 'ca455182f818043d256d85ce09c1982501e1d3e79d86535b83ae498ab4aab159',
    PACKETS: '13f6be0fbba9534f17003aca4092e44017c08764b57ebe91e516847ec23f9f0f',
    RIGHTS: 'bb2bacc5788ecaabcf86daf5b2569f467e5acf8d67b4f293318c29490033cbc1',
}
MODELS = ('H', 'B', 'M')
CASES = ('WALK', 'DENSE', 'THIN', 'LAG', 'EDGE', 'BUY_ONLY', 'SELL_ONLY')
K = ('model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256')
SIGNAL = '2020-02-28'
SCOPE = 'SYNTHETIC_ONLY'
FE = ('CUSIP.337932107', '2020-02-06')
MICROS_PER_USD = 1_000_000
MICROS_PER_CENT = 10_000
FEE_MICROS_PER_CENT = 3
BUY_MICROS_PER_CENT = MICROS_PER_CENT + FEE_MICROS_PER_CENT
SELL_MICROS_PER_CENT = MICROS_PER_CENT - FEE_MICROS_PER_CENT
CASH_FIELDS = ('case', 'model', 'reserve_usd', 'cancel_release_usd', 'price_release_usd', 'buy_debit_usd',
               'sales_due_usd', 'fees_usd', 'cash_usd', 'rights_usd', 'scope')
ORDER_FIELDS = ('case', 'model', 'security_id', 'side', 'requested_qty', 'filled_qty', 'remaining_qty',
                'held_before', 'held_after', 'required_exit', 'exit_complete', 'limit_cents', 'gross_usd', 'fee_usd',
                *CASH_FIELDS[2:7], 'scope')
AVAILABILITY_FIELDS = ('case', 'model', 'cash_signal_usd', 'reserve_usd', 'free_after_reserve_usd', 'free_test_close_usd',
                       'sales_due_usd', 'cash_after_conditional_sales_settlement_usd', 'rights_usd',
                       'actual_credit', 'actual_available', 'transition', 'submission', 'scope')
RIGHT_FIELDS = ('case', 'model', 'security_id', 'origin', 'planned_date', 'amount_usd', 'blocks_transition',
                'packet_status', 'held_before', 'sold_qty', 'held_after', 'action', 'incremental_credit_usd',
                'actual_credit', 'actual_available', 'scope')
WITNESS_FIELDS = ('error', 'case', 'model', 'correct_cash_usd', 'wrong_cash_usd', 'gap_usd',
                  'sales_due_usd', 'fe_claim_usd', 'scope')
FE_FIELDS = ('case', 'model', 'security_id', 'origin', 'action', 'claim_usd', 'rights_before_count', 'rights_after_count',
             'rights_before_usd', 'rights_after_usd', 'cash_test_close_before_credit_usd', 'credit_close_usd',
             'cash_test_close_after_credit_usd', 'free_cash_delta_inside_session_usd', 'delta_next_open_usd',
             'repeat', 'actual_credit', 'actual_available', 'scope')


class Refusal(ValueError):
    """Статус и причина отказа до формирования результата"""

    def __init__(self, status, reason):
        super().__init__(f'{status}: {reason}')
        self.status = status


def require(condition, reason):
    if not condition:
        raise Refusal('STOP', reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read_pinned(root):
    files = {}
    for path, sha in PINS.items():
        try:
            raw = (root / path).read_bytes()
        except OSError as error:
            raise Refusal('UNKNOWN', f'input_unavailable:{path}') from error
        require(digest(raw) == sha, f'input_hash_mismatch:{path}')
        files[path] = raw
    return files


def read_csv(raw, label):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
    header = reader.fieldnames
    require(header and len(header) == len(set(header)), f'{label}:invalid_header')
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), f'{label}:invalid_row')
    return rows


def keyed(rows, fields, label):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        require(all(isinstance(value, str) and value for value in key), f'{label}:invalid_key')
        require(key not in result, f'{label}:duplicate_key:{"/".join(key)}')
        result[key] = row
    return result


def integer(value):
    require(isinstance(value, str) and re.fullmatch(r'-?(0|[1-9][0-9]*)', value), 'invalid_integer')
    return int(value)


def micros(value):
    require(isinstance(value, str) and re.fullmatch(r'[0-9]+(?:\.[0-9]{1,6})?', value), 'invalid_usd_amount')
    units, _, fraction = value.partition('.')
    return int(units) * MICROS_PER_USD + int(fraction.ljust(6, '0'))


def usd(value):
    sign = '-' if value < 0 else ''
    units, subunits = divmod(abs(value), MICROS_PER_USD)
    return f'{sign}{units}.{subunits:06d}'.rstrip('0').rstrip('.')


@dataclass(frozen=True, slots=True)
class Packet:
    model: str
    issue: str
    held: int
    change: int
    limit: int
    reserve: int
    required_exit: bool


@dataclass(frozen=True, slots=True)
class Right:
    model: str
    issue: str
    origin: str
    planned: str
    amount: int
    blocks: str


@dataclass(frozen=True, slots=True)
class Flow:
    filled: int
    gross: int
    fee: int
    reserve: int
    cancel: int
    improvement: int
    buy_debit: int
    sales_due: int


def order_flow(packet, levels):
    """Свести четыре переданных уровня в целых микродолларах"""
    require(packet.change != 0 and len(levels) == 4, f'order:missing_levels:{packet.issue}')
    buy = packet.change > 0
    side = 1 if buy else -1
    filled, turnover_cents = 0, 0
    for price, qty in levels:
        require(price > 0 and side * qty >= 0, f'order:price_or_side:{packet.issue}')
        if qty:
            require(side * (packet.limit - price) >= 0, f'order:outside_limit:{packet.issue}')
        filled += qty
        turnover_cents += abs(qty) * price
    qty = abs(filled)
    requested = abs(packet.change)
    require(qty <= requested and packet.held + filled >= 0, f'order:overfill:{packet.issue}')
    fee = turnover_cents * FEE_MICROS_PER_CENT
    gross = turnover_cents * MICROS_PER_CENT
    if not buy:
        require(packet.reserve == 0, f'order:sale_reserve:{packet.issue}')
        return Flow(filled, gross, fee, 0, 0, 0, 0, turnover_cents * SELL_MICROS_PER_CENT)
    limit_cost = packet.limit * BUY_MICROS_PER_CENT
    canceled = (requested - qty) * limit_cost
    improved = (qty * packet.limit - turnover_cents) * BUY_MICROS_PER_CENT
    debit = turnover_cents * BUY_MICROS_PER_CENT
    require(min(canceled, improved) >= 0 and packet.reserve == canceled + improved + debit,
            f'order:buy_reserve_identity:{packet.issue}')
    return Flow(filled, gross, fee, packet.reserve, canceled, improved, debit, 0)


def reconcile_sources(files):
    kit = keyed(read_csv(files[KIT], 'kit'), ('path',), 'kit')
    require(len(kit) == 5 and all(kit[(path,)]['sha256'] == PINS[path] for path in (PACKETS, RIGHTS)), 'kit:role_pins')
    ready = keyed(read_csv(files[READY], 'readiness'), ('model',), 'readiness')
    require(ready.keys() == {(model,) for model in MODELS}, 'readiness:coverage')
    for (model,), row in ready.items():
        require(tuple(row[field] for field in ('signal', 'policy', 'event_coverage', 'authorization',
                     'transition', 'submission', 'price_reads')) ==
                (SIGNAL, 'STRICT', 'UNKNOWN', 'NOT_GRANTED', 'STOP', 'STOP', '0'), f'readiness:status:{model}')
        require(all(re.fullmatch(r'[0-9a-f]{64}', row[field]) for field in K[2:]), f'readiness:version:{model}')

    packets = {}
    raw_packets = keyed(read_csv(files[PACKETS], 'packets'), ('model', 'security_id'), 'packets')
    require(len(raw_packets) == 59 and {model for model, _ in raw_packets} == set(MODELS), 'packets:coverage')
    for (model, issue), row in raw_packets.items():
        require(all(row[field] == ready[(model,)][field] for field in K) and row['submission'] == 'STOP',
                f'packets:binding:{model}:{issue}')
        held, change, reserve = integer(row['held']), integer(row['change']), micros(row['reserve_usd'])
        limit = integer(row['limit_cents']) if change else 0
        required = row['required_exit'] == 'YES'
        require(held >= 0 and held + change >= 0 and row['required_exit'] in ('YES', 'NO')
                and (not required or change < 0 and held + change == 0), f'packets:quantity:{model}:{issue}')
        require((limit > 0 if change else row['limit_cents'] == 'NOT_APPLICABLE') and
                reserve == max(change, 0) * limit * BUY_MICROS_PER_CENT, f'packets:limit_or_reserve:{model}:{issue}')
        packets[(model, issue)] = Packet(model, issue, held, change, limit, reserve, required)

    rights = {}
    raw_rights = keyed(read_csv(files[RIGHTS], 'rights'), ('model', 'security_id', 'origin'), 'rights')
    require(len(raw_rights) == 18 and {model for model, _, _ in raw_rights} == set(MODELS), 'rights:coverage')
    for (model, issue, origin), row in raw_rights.items():
        require(all(row[field] == ready[(model,)][field] for field in K) and
                row['actual_credit'] == row['actual_available'] == 'UNKNOWN' and row['planned_date']
                and row['blocks_transition'] == ('YES' if (issue, origin) == FE else 'NO'), f'rights:status_or_version:{model}:{issue}')
        rights[(model, issue, origin)] = Right(model, issue, origin, row['planned_date'],
                                              micros(row['amount_usd']), row['blocks_transition'])
    for model in MODELS:
        row = ready[(model,)]
        book = [p for p in packets.values() if p.model == model]
        book_rights = [r for r in rights.values() if r.model == model]
        total_reserve = sum(p.reserve for p in book)
        require(integer(row['rows']) == len(book) and integer(row['changes']) == sum(p.change != 0 for p in book)
                and integer(row['exits']) == sum(p.required_exit for p in book)
                and micros(row['reserve_usd']) == total_reserve <= micros(row['cash_usd']), f'readiness:orders_or_reserve:{model}')
        require(integer(row['rights']) == len(book_rights) == 6 and integer(row['blocking_rights']) == 1
                and (model, *FE) in rights and micros(row['fe_usd']) == rights[(model, *FE)].amount
                and micros(row['rights_usd']) == sum(r.amount for r in book_rights), f'readiness:rights:{model}')
    return ready, packets, rights


def calculate_orders(raw, packets):
    slices = keyed(read_csv(raw, 'slices'), ('case', 'model', 'security_id', 'level'), 'slices')
    active = {key: p for key, p in packets.items() if p.change}
    require(len(active) == 41 and slices.keys() == {(case, model, issue, str(level))
            for case in CASES for model, issue in active for level in range(1, 5)}, 'slices:coverage')
    flows = {}
    for case in CASES:
        for (model, issue), packet in sorted(active.items()):
            records = [slices[(case, model, issue, str(level))] for level in range(1, 5)]
            require(all(row['scope'] == SCOPE for row in records), f'slices:scope:{case}:{model}:{issue}')
            levels = [(integer(row['price_cents']), integer(row['signed_qty'])) for row in records]
            flows[(case, model, issue)] = order_flow(packet, levels)
    return flows


def close_fe_once(rights, model):
    """Отдельная гипотеза закрытия FE без изменения исходных прав"""
    key = model, *FE
    require(key in rights, f'fe:right_already_closed_or_absent:{model}')
    copied = dict(rights)
    credit = copied.pop(key).amount
    return copied, credit


def order_rows(flows, packets):
    rows = []
    for (case, model, issue), flow in flows.items():
        p = packets[(model, issue)]
        held_after = p.held + flow.filled
        rows.append({
            'case': case, 'model': model, 'security_id': issue, 'side': 'BUY' if p.change > 0 else 'SELL',
            'requested_qty': str(abs(p.change)), 'filled_qty': str(abs(flow.filled)),
            'remaining_qty': str(abs(p.change) - abs(flow.filled)), 'held_before': str(p.held), 'held_after': str(held_after),
            'required_exit': 'YES' if p.required_exit else 'NO',
            'exit_complete': ('YES' if held_after == 0 else 'NO') if p.required_exit else 'NOT_APPLICABLE',
            'limit_cents': str(p.limit), 'gross_usd': usd(flow.gross), 'fee_usd': usd(flow.fee),
            'reserve_usd': usd(flow.reserve), 'cancel_release_usd': usd(flow.cancel),
            'price_release_usd': usd(flow.improvement), 'buy_debit_usd': usd(flow.buy_debit),
            'sales_due_usd': usd(flow.sales_due), 'scope': SCOPE,
        })
    return rows


def scenario_cash(ready, rights, flows):
    cash, availability, balances = [], [], {}
    for case in CASES:
        for model in MODELS:
            book = [flow for (mode, m, _), flow in flows.items() if mode == case and m == model]
            reserve, cancel, improve, debit, sales, fees = (
                sum(getattr(flow, field) for flow in book) for field in ('reserve', 'cancel', 'improvement', 'buy_debit', 'sales_due', 'fee')
            )
            signal = micros(ready[(model,)]['cash_usd'])
            rights_total = sum(r.amount for r in rights.values() if r.model == model)
            after_reserve = signal - reserve
            close = signal - debit
            require(reserve == micros(ready[(model,)]['reserve_usd']) and after_reserve >= 0
                    and close == after_reserve + cancel + improve, f'cash:reconciliation:{case}:{model}')
            common = {'case': case, 'model': model, 'scope': SCOPE}
            cash.append({**common, 'reserve_usd': usd(reserve), 'cancel_release_usd': usd(cancel),
                         'price_release_usd': usd(improve), 'buy_debit_usd': usd(debit), 'sales_due_usd': usd(sales),
                         'fees_usd': usd(fees), 'cash_usd': usd(close), 'rights_usd': usd(rights_total)})
            availability.append({**common, 'cash_signal_usd': usd(signal), 'reserve_usd': usd(reserve),
                                 'free_after_reserve_usd': usd(after_reserve), 'free_test_close_usd': usd(close),
                                 'sales_due_usd': usd(sales), 'cash_after_conditional_sales_settlement_usd': usd(close + sales),
                                 'rights_usd': usd(rights_total), 'actual_credit': 'UNKNOWN', 'actual_available': 'UNKNOWN',
                                 'transition': 'STOP', 'submission': 'STOP'})
            balances[(case, model)] = (close, sales, rights_total)
    return cash, availability, balances


def preserved_right_rows(rights, flows, packets):
    rows = []
    for case in CASES:
        for (model, issue, origin), r in sorted(rights.items()):
            p = packets.get((model, issue))
            flow = flows.get((case, model, issue))
            filled = flow.filled if flow is not None else 0
            rows.append({
                'case': case, 'model': model, 'security_id': issue, 'origin': origin, 'planned_date': r.planned,
                'amount_usd': usd(r.amount), 'blocks_transition': r.blocks,
                'packet_status': 'IN_PACKET' if p is not None else 'ABSENT_FROM_PACKET',
                'held_before': str(p.held) if p is not None else 'UNKNOWN', 'sold_qty': str(max(0, -filled)),
                'held_after': str(p.held + filled) if p is not None else 'UNKNOWN',
                'action': 'PRESERVE', 'incremental_credit_usd': '0', 'actual_credit': 'UNKNOWN',
                'actual_available': 'UNKNOWN', 'scope': SCOPE,
            })
    return rows


def maximum_overstatements(balances, rights):
    candidates = {name: [] for name in ('SALE_PROCEEDS', 'FE_CLAIM', 'BOTH')}
    for (case, model), (close, sales, _) in balances.items():
        fe = rights[(model, *FE)].amount
        for name, gap in (('SALE_PROCEEDS', sales), ('FE_CLAIM', fe), ('BOTH', sales + fe)):
            candidates[name].append((gap, case, model, close, sales, fe))
    rows = []
    for name, items in candidates.items():
        maximum = max(item[0] for item in items)
        for gap, case, model, close, sales, fe in items:
            if gap == maximum:
                rows.append({'error': name, 'case': case, 'model': model, 'correct_cash_usd': usd(close),
                             'wrong_cash_usd': usd(close + gap), 'gap_usd': usd(gap),
                             'sales_due_usd': usd(sales), 'fe_claim_usd': usd(fe), 'scope': SCOPE})
    return rows


def fe_test_rows(balances, rights):
    rows = []
    for (case, model), (cash, _, rights_total) in balances.items():
        after, credit = close_fe_once(rights, model)
        repeat = 'NOT_REJECTED'
        try:
            close_fe_once(after, model)
        except Refusal:
            repeat = 'STOP'
        require(repeat == 'STOP', f'fe:replayed_close:{case}:{model}')
        after_total = sum(r.amount for r in after.values() if r.model == model)
        require(len(rights) - len(after) == 1 and after.keys() == rights.keys() - {(model, *FE)}
                and rights_total == after_total + credit, f'fe:reconciliation:{case}:{model}')
        rows.append({'case': case, 'model': model, 'security_id': FE[0], 'origin': FE[1], 'action': 'CLOSE_CONDITIONAL',
                     'claim_usd': usd(credit), 'rights_before_count': '6', 'rights_after_count': '5',
                     'rights_before_usd': usd(rights_total), 'rights_after_usd': usd(after_total),
                     'cash_test_close_before_credit_usd': usd(cash), 'credit_close_usd': usd(credit),
                     'cash_test_close_after_credit_usd': usd(cash + credit), 'free_cash_delta_inside_session_usd': '0',
                     'delta_next_open_usd': usd(credit), 'repeat': repeat, 'actual_credit': 'UNKNOWN',
                     'actual_available': 'UNKNOWN', 'scope': SCOPE})
    return rows


def prepare(files):
    try:
        ready, packets, rights = reconcile_sources(files)
        flows = calculate_orders(files[SLICES], packets)
        cash, availability, balances = scenario_cash(ready, rights, flows)
        return {
            'cash.csv': (CASH_FIELDS, cash),
            'orders.csv': (ORDER_FIELDS, order_rows(flows, packets)),
            'availability.csv': (AVAILABILITY_FIELDS, availability),
            'rights.csv': (RIGHT_FIELDS, preserved_right_rows(rights, flows, packets)),
            'overstatements.csv': (WITNESS_FIELDS, maximum_overstatements(balances, rights)),
            'fe_close_test.csv': (FE_FIELDS, fe_test_rows(balances, rights)),
        }
    except Refusal:
        raise
    except (ValueError, KeyError, TypeError, ArithmeticError, csv.Error) as error:
        raise Refusal('STOP', 'invalid_or_contradictory_input') from error


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def build(root, output):
    tables = prepare(read_pinned(root))
    output.mkdir(parents=True, exist_ok=False)
    for name, (fields, rows) in tables.items():
        write_csv(output / name, fields, rows)
    versions = ({'path': path, 'sha256': sha} for path, sha in sorted(PINS.items()))
    write_csv(output / 'input_versions.csv', ('path', 'sha256'), versions)
    names = sorted((*tables, 'input_versions.csv'))
    hashes = [f'{digest((output / name).read_bytes())}  {name}\n' for name in names]
    (output / 'output.sha256').write_text(''.join(hashes), encoding='utf-8')


def main(argv):
    if len(argv) != 3:
        raise SystemExit('использование: run.py ROOT OUTPUT')
    try:
        build(Path(argv[1]).resolve(), Path(argv[2]).resolve())
    except Refusal as error:
        raise SystemExit(str(error)) from error


if __name__ == '__main__':
    main(sys.argv)
