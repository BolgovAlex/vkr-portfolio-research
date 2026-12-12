"""Датированные термы корпоративных действий и стандартный расчет S48."""

from collections import Counter, defaultdict
import csv
from decimal import Decimal
import gzip
from hashlib import file_digest
import io
import json
from pathlib import Path
from zipfile import ZipFile

from .engine import require


COMPLETION = 'research/completion'
DIVIDENDS = 's01_dividend_basis/cash_terms.csv.gz'
FLAGS = 's01_48_source_admission/dividend_events.csv.gz'
UNFLAGGED = 's01_dividend_basis/unflagged_cash_terms.csv'
SPLITS = 's01_48_source_admission/verified_split_flags.csv'
SPINS = 's01_48_source_admission/spin_off_flags.csv'
EXCEPTIONS = 's01_nyse_exdate/issuer_terms_by_signal.csv'
RETIRED = 's01_48_source_admission/retired_issue_evidence.json'
MERGERS = 's01_monthly_paths/corporate_events.json'
OUTSIDE_CONTROLS = 's01_identity_continuity/corporate_rights.md'
CONTINGENT_RIGHTS = 's01_identity_continuity/contingent_rights.md'
# Даты и идентификаторы из контрольных карточек широкого S02.
CONTROLS = (
    ('2022-03-31', '2022-04-01', 'PBCT', '712704105', 'MTB', '55261F104', True, True),
    ('2022-09-30', '2022-10-03', 'DRE', '264411505', 'PLD', '74340W103', True, True),
    ('2023-04-28', '2023-05-03', 'FRC', '33616C100', 'FRCB', '33616C100', False, False),
    ('2025-07-31', '2025-08-28', 'WBA', '931427108', '', '', False, True),
    ('2022-01-31', '2022-02-14', 'XLNX', '983919101', 'AMD', '007903107', True, True),
    ('2022-05-31', '2022-06-08', 'CERN', '156782104', '', '', False, True),
    ('2022-08-31', '2022-09-30', 'CTXS', '177376100', '', '', False, True),
    ('2022-11-30', '2022-12-22', 'ABMD', '003654100', '', '', False, True),
    ('2024-10-31', '2024-11-22', 'MRO', '565849106', 'COP', '20825C104', True, True),
    ('2024-11-29', '2024-12-18', 'CTLT', '148806102', '', '', False, True),
)
CNS = 'm06_settlement_extension/cns_observations/daily.csv'
SETTLE = 'm06_settlement_extension/trade_dates.csv'
TERMINAL_CALENDAR = 's01_dividend_basis/terminal_settlement_calendar.csv'
OCTOBER = '2023-09-29'
B_NAME = 'S01_B_2026-12-12_R2'


def read_csv(path):
    opener = gzip.open if path.suffix == '.gz' else Path.open
    with opener(path, 'rt', encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def hash_file(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def read_october_b(transfer, name="events.csv"):
    folder = transfer / 'output' / B_NAME
    if folder.is_dir():
        return read_csv(folder / name)
    with ZipFile(folder.with_suffix('.zip')) as archive:
        raw = archive.read(f'{B_NAME}/{name}')
    return list(csv.DictReader(io.StringIO(raw.decode('utf-8'))))


def standard_calendar(base, schedules):
    observed = read_csv(base / CNS)
    market = [row['date'] for row in observed if row['xnys_trading_session'] == '1']
    cns = [row['date'] for row in observed if row['candidate_standard_equity_settlement_day'] == '1']
    older = read_csv(base / SETTLE)
    terminal = read_csv(base / TERMINAL_CALENDAR)
    result = {}
    for row in [*older, *terminal]:
        day = row['trade_date']
        lag = 2 if day < '2024-05-28' else 1
        settlement = [date for date in cns if date > day][lag - 1]
        opening = next(date for date in market if date > settlement)
        require(day in market and day not in result, 'Торговый день расчета повторен или отсутствует')
        require((settlement, opening) == (row['candidate_settlement_date'], row['candidate_first_open_with_proceeds'])
                and int(row.get('standard_lag', lag)) == lag, f'Расходится расчетный календарь на {day}')
        result[day] = {'settlement': settlement, 'first_open': opening, 'lag': lag}
    required = {day for schedule in schedules.values() for day in schedule}
    require(required <= result.keys() and len(result) == 1024, 'Не покрыт расчетный календарь')
    return result, dict(Counter(result[day]['lag'] for day in required))


def collect_dividends(base, b, schedules, pools, events, links):
    terms = read_csv(base / DIVIDENDS)
    flags = read_csv(base / FLAGS)
    observed = {(row['security_id'], row['ex_session']) for row in flags if 'dividends' in row['provider_event_types']}
    require(observed == {(row['security_id'], row['provider_ex_date']) for row in terms}
            and len(terms) == len(observed) == 4091, 'Разошлись флаги и датированные денежные термы')
    by_issue = defaultdict(list)

    def offer(row, ex, expected, source):
        issue = row['security_id']
        event_id = f'dividend/{issue}/{ex}'
        require(event_id not in events, 'Повтор выплаты по выпуску и экс-дате')
        events[event_id] = {
            'issue': issue, 'effective': ex, 'scheduled_pay': expected, 'kind': 'dividend',
            'needs_stock': False, 'needs_cash': True, 'source': source, 'symbol': row['symbol'],
        }
        by_issue[issue].append(event_id)

    for row in terms:
        offer(row, row['provider_ex_date'], row['scheduled_pay_date'], DIVIDENDS)
    for row in read_csv(base / UNFLAGGED):
        offer(row, row['bzx_ex_date'], row['scheduled_pay_date'], UNFLAGGED)

    cohort = defaultdict(Counter)
    for signal, issues in pools.items():
        first, last = schedules[signal][0], schedules[signal][-1]
        for issue in issues:
            for event_id in by_issue[issue]:
                event = events[event_id]
                ex, pay = event['effective'], event['scheduled_pay']
                if not (first <= ex <= last or ex < first <= pay):
                    continue
                links[signal, issue].add(event_id)
                cohort[signal]['incoming' if ex < first else 'in_window'] += 1
                cohort[signal]['scheduled_after_exit'] += pay > last

    for row in b:
        if row['scope'] != '313: возможная задержка до входа':
            continue
        issue, day = row['security_id'], row['ex_date_provider']
        event_id = f'dividend/{issue}/{day}'
        require(events[event_id]['scheduled_pay'] == row['payment_scheduled_date'] == '2023-10-01'
                and event_id not in links[OCTOBER, issue], 'Задержка октября дублирует известное право')
        links[OCTOBER, issue].add(event_id)
        events[event_id]['late_payment_other_account_witness'] = True
        cohort[OCTOBER]['possible_late_payment'] += 1

    october_cash = {(events[event]['issue'], events[event]['effective'], events[event]['scheduled_pay'])
                    for (signal, _), ids in links.items() if signal == OCTOBER for event in ids}
    frozen_october = {(row['security_id'], row['ex_date_provider'], row['payment_scheduled_date'])
                      for row in b if row['scope'].startswith('313:')}
    require(october_cash == frozen_october and len(october_cash) == 108,
            'События октября не совпали с принятым B R2')
    return cohort, flags


def collect_transitions(base, b, contingent, schedules, rosters, pools, events, links, book_links, flags):
    covered_flags = set()

    def register(issue, effective, kind, source, *, stock=True, cash=False, **other):
        event_id = f'{kind}/{issue}/{effective}'
        row = {'issue': issue, 'effective': effective, 'scheduled_pay': '', 'kind': kind,
               'needs_stock': stock, 'needs_cash': cash, 'source': source, **other}
        if event_id in events:
            require(events[event_id] == row, 'Несовместимые описания перехода')
        else:
            events[event_id] = row
        return event_id

    def link(event_id, signal):
        issue = events[event_id]['issue']
        successor = events[event_id].get('successor_issue')
        if issue in pools[signal]:
            links[signal, issue].add(event_id)
        else:
            book_links[signal].add(event_id)
        if successor and successor != issue and successor in pools[signal]:
            links[signal, successor].add(event_id)

    for row in read_csv(base / SPLITS):
        issue = row['security_id']
        marker, effective = row['provider_flag_date'], row['authority_split_or_ex_distribution_trading_date']
        covered_flags.add((issue, marker))
        event = register(issue, effective, 'split', SPLITS, cash=True, cash_conditional=True,
                         symbol=row['symbol'], ratio=row['official_split_ratio'])
        for signal, days in schedules.items():
            if issue in pools[signal] and days[0] <= effective <= days[-1]:
                link(event, signal)

    spin_rows = {(row['parent_symbol'], row['provider_flag_date']): row for row in read_csv(base / SPINS)}
    for scope in read_csv(base / 's01_spin_off_market/by_signal.csv'):
        row = spin_rows[scope['parent_symbol'], scope['marker_session']]
        issue = 'CUSIP.' + row['parent_cusip']
        marker = row['provider_flag_date']
        covered_flags.add((issue, marker))
        successor = 'CUSIP.' + row['distributed_cusip'] if row['distributed_cusip'] else ''
        event = register(issue, marker, 'spin_off', SPINS, cash=True, cash_conditional=True,
                         symbol=row['parent_symbol'], successor_symbol=row['distributed_symbol'],
                         successor_issue=successor, record_date=row['record_date'],
                         distribution_date=row['issuer_distribution_date'],
                         regular_trading_date=row['regular_way_trading_date'],
                         ratio=f"{row['distributed_shares']}:{row['qualifying_parent_shares']}")
        link(event, scope['signal'])

    retired = json.loads((base / RETIRED).read_bytes())['issues']
    for issue, row in retired.items():
        day = row['first_session_with_successor']
        event = register(issue, day, 'successor_transition', RETIRED, cash=row['symbol'] == 'LRCX',
                         cash_conditional=row['symbol'] == 'LRCX', symbol=row['symbol'],
                         successor_issue=row['successor_security_id'], successor_symbol=row['symbol'])
        for signal, days in schedules.items():
            if issue in pools[signal] and day <= days[-1]:
                link(event, signal)

    for row in read_csv(base / EXCEPTIONS):
        issue, signal = row['security_id'], row['signal']
        child = next((key for key, ticker in rosters[signal].items() if ticker == row['credited_symbol']), '')
        event = register(issue, row['ex_date'], f"control_{row['action']}", EXCEPTIONS, cash=True,
                         cash_conditional=True, symbol=row['symbol'], record_date=row['record_date'],
                         distribution_date=row['distribution_date'], successor_symbol=row['credited_symbol'],
                         ratio=f"{row['ratio_numerator']}:{row['ratio_denominator']}")
        link(event, signal)
        if child != issue and child in pools[signal]:
            links[signal, child].add(event)

    for row in json.loads((base / MERGERS).read_bytes()):
        issue, signal, day = row['security_id'], row['signal'], row['effective']
        successor = row['successor_security_id'] or ''
        stock = Decimal(row['successor_ratio']) > 0
        fixed_cash = Decimal(row['fixed_cash_per_share_usd']) > 0
        event = register(issue, day, 'merger', MERGERS, stock=stock, cash=fixed_cash or stock,
                         cash_conditional=stock and not fixed_cash, successor_issue=successor,
                         successor_symbol=row['successor'] or '', symbol=row['ticker'])
        link(event, signal)

    for signal, day, ticker, cusip, successor_symbol, successor_cusip, stock, cash in CONTROLS:
        issue = f'CUSIP.{cusip}'
        require(rosters[signal].get(issue) == ticker, f'Контроль перехода не связан с широким S02: {ticker}')
        successor = f'CUSIP.{successor_cusip}' if successor_cusip else ''
        kind = 'listing_continuity' if ticker == 'FRC' else 'outside_roster_transition'
        event = register(issue, day, kind, OUTSIDE_CONTROLS, stock=stock, cash=cash,
                         cash_conditional=stock and cash, symbol=ticker, successor_issue=successor,
                         successor_symbol=successor_symbol)
        link(event, signal)
        if ticker in {'ABMD', 'WBA'}:
            contingent_event = register(issue, day, 'contingent_merger_right', CONTINGENT_RIGHTS,
                                        stock=False, cash=True, contingent_payout=True, symbol=ticker)
            link(contingent_event, signal)

    for row in flags:
        issue, day, signal = row['security_id'], row['ex_session'], row['signal']
        if row['unattributed_event_types_after_retirement']:
            event = register(issue, day, 'flag_after_retirement', FLAGS, stock=False,
                             symbol=row['symbol'], type_unverified=True)
        elif 'splits' in row['provider_event_types'] and (issue, day) not in covered_flags:
            event = register(issue, day, 'unresolved_action_flag', FLAGS, stock=False,
                             symbol=row['symbol'], type_unverified=True)
        else:
            continue
        link(event, signal)

    category = {
        'ATVI': ('cash_merger', False, True, ''),
        'MMP': ('cash_and_stock_merger', True, True, 'OKE'),
        'DHR': ('spin_off', True, True, 'VLTO'),
    }
    for row in b:
        ticker = row['ticker']
        if row['scope'].startswith('313:') or ticker not in category:
            continue
        kind, stock, cash, successor = category[ticker]
        next_issue = next((key for key, value in rosters[OCTOBER].items() if value == successor), '')
        event = register(row['security_id'], row['right_effective_date'], kind, B_NAME + '/events.csv',
                         stock=stock, cash=cash, cash_conditional=ticker == 'DHR', symbol=ticker,
                         successor_issue=next_issue, successor_symbol=successor,
                         distribution_date=row['distribution_scheduled_date'])
        link(event, OCTOBER)

    timing = {
        'CT-DEN-XOM': ('2023-11-02', '', True, True),
        'CT-NEWCREST-NEM': ('2023-11-06', '', True, True),
        'CT-NEWCREST-SPECIAL': ('2023-10-19', '2023-10-27', False, True),
        'CT-VMW-AVGO': ('2023-11-22', '', True, True),
    }
    require({row['event_id'] for row in contingent} == timing.keys() and len(contingent) == len(timing),
            'Изменились октябрьские контроли переходов')
    for row in contingent:
        effective, pay, stock, cash = timing[row['event_id']]
        successor = row['successor_in_313']
        next_issue = next(key for key, ticker in rosters[OCTOBER].items() if ticker == successor)
        kind = 'contingent_transition' if stock else 'contingent_cash_right'
        event_id = register(row['predecessor'], effective, kind, B_NAME + '/contingent_transitions.csv',
                            stock=stock, cash=cash, cash_conditional=row['event_id'] == 'CT-DEN-XOM',
                            symbol=row['predecessor'], successor_symbol=successor, successor_issue=next_issue,
                            known_timing=row['known_dates'], control_id=row['event_id'])
        events[event_id]['scheduled_pay'] = pay
        link(event_id, OCTOBER)


def load_corporate(root, transfer, schedules, rosters, pools):
    base = root / COMPLETION
    schedule, lags = standard_calendar(base, schedules)
    b = read_october_b(transfer)
    events, links, book_links = {}, defaultdict(set), defaultdict(set)
    cohort, flags = collect_dividends(base, b, schedules, pools, events, links)
    contingent = read_october_b(transfer, 'contingent_transitions.csv')
    collect_transitions(base, b, contingent, schedules, rosters, pools, events, links, book_links, flags)
    hashes = {path: hash_file(base / path) for path in (
        DIVIDENDS, FLAGS, UNFLAGGED, SPLITS, SPINS, EXCEPTIONS, RETIRED, MERGERS, OUTSIDE_CONTROLS, CONTINGENT_RIGHTS,
        CNS, SETTLE, TERMINAL_CALENDAR,
        's01_spin_off_market/by_signal.csv',
    )}
    audit = {
        'base_hashes': hashes, 'standard_dates': len(schedule), 'standard_lags_on_required_sessions': lags,
        'events_by_kind': dict(Counter(row['kind'] for row in events.values())),
        'source_flag_links': len(flags), 'dividend_cohorts': {signal: dict(cohort[signal]) for signal in schedules},
        'account_event_links': {signal: sorted(event_ids) for signal, event_ids in book_links.items()},
    }
    return events, {key: tuple(sorted(ids)) for key, ids in links.items()}, schedule, audit
