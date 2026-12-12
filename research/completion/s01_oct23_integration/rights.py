"""Доказательства права, проводки и доступности на октябрьском окне S01."""

from collections import Counter
import csv
from datetime import date
from decimal import Decimal
import gzip
import io
import json


SCOPES = {
    '313: ex-date в окне': 'in_window',
    '313: возможное требование на входе': 'incoming',
    '313: возможная задержка до входа': 'possible_late_payment',
}
UNKNOWN = 'unverified'
ACCOUNT_CRITERIA = {
    'opening_book': 'opening_book_unverified',
    'action_coverage': 'action_coverage_incomplete',
    'model_entitlement': 'model_entitlements_unverified',
    'model_stock_delivery': 'model_stock_delivery_unverified',
    'model_postings': 'model_postings_unverified',
    'model_cash_availability': 'model_cash_availability_unverified',
    'model_trade_settlement': 'model_trade_settlement_unverified',
}
CONTROL_RULES = {
    'ATVI': ('cash_merger', '', 'eligible_ATVI_held_at_merger'),
    'K': ('spin_off', 'KLG', 'eligible_K_held_before_ex_date_and_due_bills'),
    'MMP': ('cash_and_stock_merger', 'OKE', 'eligible_MMP_held_before_merger'),
    'DHR': ('spin_off', 'VLTO', 'eligible_DHR_held_with_regular_way_right'),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def csv_rows(payload):
    return list(csv.DictReader(io.StringIO(payload.decode('utf-8'), newline='')))


def index_rows(rows, *columns):
    index = {tuple(row[col] for col in columns): row for row in rows}
    require(len(index) == len(rows), f'Повтор в ключе {columns}')
    return index


def verified_cash(posting, available, *, same_account):
    def as_date(value):
        try:
            stamp = date.fromisoformat(value)
        except (TypeError, ValueError):
            return None
        return stamp if stamp.isoformat() == value else None

    posting_date, available_date = as_date(posting), as_date(available)
    posted = same_account and posting_date is not None
    spendable = posted and available_date is not None and available_date >= posting_date
    return {
        'cash_posting': 'confirmed' if posted else UNKNOWN,
        'cash_availability': 'confirmed' if spendable else UNKNOWN,
        'cash_spendable': spendable,
    }


def check_dividend_keys(events, roster, completion, entry, exit_):
    published = csv_rows((completion / 's01_oct23/rights_events.csv').read_bytes())
    cash = csv_rows(gzip.decompress((completion / 's01_dividend_basis/cash_terms.csv.gz').read_bytes()))
    def date_tuple(item, ex, pay, amount):
        return item['security_id'], item[ex], item['record_date'], item[pay], Decimal(item[amount])

    registry = {}
    for name in SCOPES.values():
        registry[name] = {
            date_tuple(row, 'ex_date_provider', 'payment_scheduled_date', 'gross_usd_per_parent_share')
            for row in events if SCOPES[row['scope']] == name
        }
    flags = {
        date_tuple(row, 'date', 'pay_date', 'cash_usd') for row in published
        if row['security_id'] in roster and row['kind'] == 'dividends' and entry <= row['date'] <= exit_
    }
    incoming = {
        date_tuple(row, 'provider_ex_date', 'scheduled_pay_date', 'source_amount_in_event_basis_usd')
        for row in cash if row['security_id'] in roster
        and row['provider_ex_date'] < entry <= row['scheduled_pay_date']
    }
    late = {
        date_tuple(row, 'provider_ex_date', 'scheduled_pay_date', 'source_amount_in_event_basis_usd')
        for row in cash if row['security_id'] in roster and row['symbol'] in {'ADP', 'NTRS', 'TXT'}
        and row['provider_ex_date'] < entry and row['scheduled_pay_date'] == '2023-10-01'
    }
    require(registry == {'in_window': flags, 'incoming': incoming, 'possible_late_payment': late},
            'Ключи или условия дивидендов B расходятся с замороженными слоями')


def compare_krs(read, dividends):
    events = index_rows(dividends, 'event_id')
    matches = index_rows(csv_rows(read('krs_match_by_event.csv')), 'event_id')
    require(matches.keys() == events.keys(), 'Не совпал набор ключей KRS и дивидендов')
    evidence = json.loads(read('krs_dividend_witnesses.json'))
    groups = evidence['account_event_groups']
    counts = Counter()
    for group in groups:
        key = (group['event_id'],)
        event = events[key]
        require((group['security_id'], group['report_trade_date'], group['contract_settlement_date'])
                == (event['security_id'], event['ex_date_provider'], event['payment_scheduled_date']),
                'KRS не совпал по выпуску, экс-дате и расчету')
        require(group['cash_available_for_purchase'] is None
                and group['evidence_scope'].startswith('другой институциональный счет'),
                'KRS вышел за границы свидетельства о чужом счете')
        counts[key] += 1
    require(all(int(matches[key]['matched_groups']) == counts[key] for key in events),
            'Не совпало распределение групп KRS по событиям')
    require(sum(group['component_count'] for group in groups) == len(evidence['matched_rows']),
            'Не совпало количество компонентов KRS')
    residual = {key[0] for key in events if not counts[key]}
    require(residual == {row['event_id'] for row in evidence['unmatched_events']}, 'Изменились остатки KRS')
    differences = [Decimal(group['difference_usd']) for group in groups]
    return counts, {
        'matched_events': len(counts),
        'groups': len(groups),
        'components': len(evidence['matched_rows']),
        'exact_amount_groups': differences.count(Decimal(0)),
        'max_abs_amount_difference_usd': str(max(map(abs, differences))),
        'reported_after_contract_groups': sum(
            group['reported_date'] > group['contract_settlement_date'] for group in groups
        ),
        'model_cash_groups': 0,
    }


def review_events(read, roster, issue_keys, completion, entry, exit_, settlements):
    events = csv_rows(read('events.csv'))
    by_key = index_rows(events, 'event_id')
    dividends = [row for row in events if row['scope'] in SCOPES]
    index_rows(dividends, 'security_id', 'ex_date_provider')
    require(set(row['security_id'] for row in dividends) <= roster.keys(),
            'Дивиденд прикреплен к выпуску за пределами состава')
    require(all(row['ticker'] == roster[row['security_id']] for row in dividends),
            'Разошлась датированная идентичность дивидендов B')
    require(all(not any(row[name] for name in (
        'actual_delivery_date', 'actual_cash_posting_date', 'actual_cash_available_date',
    )) for row in by_key.values()), 'Неожиданная фактическая проводка в выпуске B R2')
    check_dividend_keys(dividends, roster, completion, entry, exit_)
    matches, krs = compare_krs(read, dividends)

    output, residuals = [], []
    ordered = sorted(dividends, key=lambda row: (row['security_id'], row['ex_date_provider']))
    for row in ordered:
        issue = issue_keys[row['security_id']]
        ex, pay, record = (row[name] for name in ('ex_date_provider', 'payment_scheduled_date', 'record_date'))
        phase = SCOPES[row['scope']]
        match = bool(matches[(row['event_id'],)])
        if not match:
            residuals.append({'issue': issue, 'ticker': row['ticker'], 'ex_date': ex, 'scheduled_pay': pay})
        if ex == entry:
            require(settlements[entry]['expected_settlement'] > record, 'Изменился расчет покупки в экс-день')
        if ex == exit_:
            require(settlements[exit_]['expected_settlement'] > record, 'Изменился расчет продажи на выходе')
        snapshot = row['primary_source_snapshot_status']
        saved = snapshot.startswith(('сохранены HTTP-байты', 'копия HTTP 200'))
        document = 'saved' if saved else 'hash_only' if row['primary_source_sha256'] else 'hash_unavailable'
        output.append({
            'issue': issue, 'ex_date': ex, 'phase': phase, 'record_date': record,
            'expected_pay_date': pay,
            'expected_cash': 'declared_gross_terms_only',
            'scheduled_vs_exit': 'after' if pay > exit_ else 'on' if pay == exit_ else 'before',
            'right_condition': 'pre_window_position_or_entitlement' if ex <= entry else 'position_before_ex_date',
            'new_entry_buy_entitlement': 'excluded' if ex <= entry else 'conditional_on_holding',
            'exit_treatment': 'retain_if_entitled_and_unsettled',
            'model_entitlement': UNKNOWN, 'stock_delivery': 'not_applicable',
            'primary_document': document,
            'krs': 'other_account' if match else 'no_matching_dv',
            **verified_cash(row['actual_cash_posting_date'], row['actual_cash_available_date'], same_account=False),
            'reasons': 'position_or_entitlement_unverified|posting_unverified|availability_unverified',
        })

    controls = [row for row in events if row['scope'] not in SCOPES]
    universe = index_rows(csv_rows(read('universe_evidence.csv')), 'ticker')
    scans = csv_rows(read('transition_evidence.csv'))
    require({row['ticker'] for row in controls} == CONTROL_RULES.keys()
            and len(controls) == len(CONTROL_RULES), 'Изменились контрольные переходы')
    require(all(universe[(ticker,)]['signal_nominal_and_window'] == 'False на всех 21'
                and int(universe[(ticker,)]['s02_signal_dates']) == 21 for ticker in ('ATVI', 'K')),
            'Изменился датированный допуск ATVI или K')
    require(int(universe[('MMP',)]['s02_signal_dates']) == 0
            and not any(row['recipient'] in {'ATVI', 'K'} for row in scans),
            'Обнаружен новый путь получения MMP, ATVI или K')

    transitions = []
    by_ticker = {ticker: issue_keys[security] for security, ticker in roster.items()}
    for row in sorted(controls, key=lambda item: item['ticker']):
        ticker = row['ticker']
        kind, successor, condition = CONTROL_RULES[ticker]
        require(row['security_id'] not in roster, 'Контрольный предшественник оказался в составе')
        transitions.append({
            'transition': f'{ticker}_to_{successor}' if successor else ticker, 'kind': kind,
            'target_issue': by_ticker.get(successor, ''), 'effective_or_expected_date': row['right_effective_date'],
            'right_condition': condition,
            'model_entitlement': UNKNOWN, 'stock_delivery': UNKNOWN if successor else 'not_applicable',
            **verified_cash(row['actual_cash_posting_date'], row['actual_cash_available_date'], same_account=False),
            'reasons': 'opening_position_or_transition_unverified|posting_unverified|availability_unverified',
        })
    for row in sorted(csv_rows(read('contingent_transitions.csv')), key=lambda item: item['event_id']):
        cash_only = row['event_id'] == 'CT-NEWCREST-SPECIAL'
        transitions.append({
            'transition': row['event_id'],
            'kind': 'contingent_cash_dividend' if cash_only else 'contingent_control',
            'target_issue': by_ticker[row['successor_in_313']], 'effective_or_expected_date': row['known_dates'],
            'right_condition': 'eligible_predecessor_held',
            'model_entitlement': UNKNOWN, 'stock_delivery': 'not_applicable' if cash_only else UNKNOWN,
            **verified_cash('', '', same_account=False),
            'reasons': 'opening_position_or_transition_unverified|posting_unverified|availability_unverified',
        })
    metadata = {
        'count_by_phase': dict(Counter(row['phase'] for row in output)),
        'count_by_schedule_vs_exit': dict(Counter(row['scheduled_vs_exit'] for row in output)),
        'in_window_schedule_vs_exit': dict(Counter(row['scheduled_vs_exit'] for row in output
                                                   if row['phase'] == 'in_window')),
        'issues_with_dividend_evidence': len({row['issue'] for row in output}),
        'incoming_documents': dict(Counter(row['primary_document'] for row in output if row['phase'] == 'incoming')),
        'krs': {**krs, 'unmatched': sorted(residuals, key=lambda row: row['ticker'])},
        'entry_ex_date': sorted(row['ticker'] for row in dividends if row['ex_date_provider'] == entry),
        'exit_ex_date': sorted(row['ticker'] for row in dividends if row['ex_date_provider'] == exit_),
        'model_entitlements_confirmed': sum(row['model_entitlement'] == 'confirmed' for row in output + transitions),
        'applicable_stock_deliveries': sum(row['stock_delivery'] != 'not_applicable' for row in transitions),
        'model_stock_deliveries_confirmed': sum(row['stock_delivery'] == 'confirmed' for row in transitions),
        'model_postings_confirmed': sum(row['cash_posting'] == 'confirmed' for row in output + transitions),
        'model_cash_spendable_events': sum(row['cash_spendable'] for row in output + transitions),
        'amount_available_for_reinvestment': None,
    }
    return output, transitions, metadata


def review_settlements(read, days, signal, hold_sessions, frozen):
    rows = csv_rows(read('settlement_calendar.csv'))
    trade_days = [signal, *hold_sessions]
    expected = index_rows([row for row in frozen if row['trade_date'] in trade_days], 'trade_date')
    require([row['trade_date'] for row in rows] == trade_days, 'Другие даты расчета B')
    columns = ('standard_lag', 'candidate_settlement_date', 'candidate_first_open_with_proceeds')
    output = {}
    for row in rows:
        day = row['trade_date']
        later = [item for item in days if item > day]
        settlement = [item for item in later if item != '2023-10-09'][1]
        opening = next(item for item in later if item > settlement)
        check = tuple(row[name] for name in columns)
        require(check == ('2', settlement, opening) == tuple(expected[(day,)][name] for name in columns),
                f'Расходится календарь T+2 для {day}')
        output[day] = {
            'trade_date': day, 'expected_settlement': settlement, 'expected_first_open': opening,
            'expected_proceeds': 'conditional_T_plus_2_S04',
            'model_settlement': UNKNOWN,
            **verified_cash('', '', same_account=False),
        }
    return output
