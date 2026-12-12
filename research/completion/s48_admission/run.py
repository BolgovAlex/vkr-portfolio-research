"""Пересчитать допуск S01 на всех 48 замороженных интервалах."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
from importlib.metadata import version
import io
import json
from pathlib import Path
import platform

import exchange_calendars as xcals
import pandas as pd

from research.completion.s01_48_source_admission import audit as previous
from research.completion.s01_monthly_paths import audit as monthly
from research.completion.s01_oct23_integration import run as accepted_october
from tools.data_foundation import m02_reserved_cfo_crosscheck as cfo
from tools.data_foundation import m02_reserved_join as joint
from tools.stage_close.s03 import ROOT

from .confirmations import load_confirmations
from .corporate import read_csv, hash_file, load_corporate
from .engine import Evidence, Window, action_state, book_action_reasons, require, summarize_window


HERE = Path(__file__).resolve().parent
BASE = '52eccb6e5ba5ddfc6cc4f99d61e6c4b3b8130b2a'
TASK = '214124821c330c19259afa0571e48eea1d2aeeb9'
COMPLETION = HERE.parent
OCTOBER = '2023-09-29'
FROZEN_MANIFEST = HERE / 'manifest.json'
PRICE_GAPS = {'primary_daily_price_unverified', 'dated_issue_identity_unverified'}
BOOK_GAPS = {'opening_book_unverified', 'closing_book_unverified', 'pending_orders_unverified',
             'book_reconciliation_unverified', 'active_positions_unverified'}
RULES = {
    'primary_daily_price_unverified': ('A', 'daily_price', 'Замороженные CTA и датированные NOCP',
                                      'Нет точной первичной отметки для выпуска и сессии',
                                      'Номинальный Close основной площадки с датированным MIC и положительным объемом'),
    'dated_issue_identity_unverified': ('A', 'identity', 'S02, dated_assignments, Master и переходы CUSIP',
                                        'Тикер без достаточной связи или старый выпуск после смены',
                                        'Связка SEC ID, CUSIP, тикер, MIC и отсечка действия Master или successor'),
    'primary_listing_unverified': ('A', 'primary_listing', 'NYSE Master, ITCH Stock Directory, BZX Listings',
                                   'Основной листинг на дату сделки не подтвержден',
                                   'Датированный Master/Stock Directory по выпуску и основной площадке'),
    'market_print_unverified': ('A', 'market_print', 'NYSE Trades, CTA/UTP, Nasdaq CrossStats, BZX',
                                'Нет подтвержденного первичного принта по ключу',
                                'Сообщение аукциона с trade ID, MIC, временем, ценой, объемом и условием либо штатное подтверждение иного исхода'),
    'trade_status_unverified': ('A', 'pre_print_status', 'NYSE Admin/Trades, Nasdaq RSS, BZX',
                                'Статус непосредственно перед принтом не установлен',
                                'Последнее датированное состояние основной площадки, sequence и timestamp до принта'),
    'correction_chain_unverified': ('A', 'corrections', 'CTA CXE/PRIORDAY и сохраненные квитанции',
                                    'Выборка исправлений не связывает всю цепочку с сделкой',
                                    'Связанные по trade ID сообщения отмен/исправлений и покрытие позднего горизонта'),
    'order_plan_unverified': ('A', 'order_plan', 'Terra A, регистр поручений для резерва',
                              'Рыночные записи не устанавливают предусмотренное поручение',
                              'Журнал политики с account/issue/order ID и разрешением или явным отсутствием заявки'),
    'order_registration_unverified': ('A', 'registration', 'Регистр поручений',
                                       'Поручение не подтверждено',
                                       'Квитанция отправки или регистрации конкретного order ID'),
    'order_admissibility_unverified': ('A', 'admissibility', 'Регистр поручений',
                                       'Допуск конкретной заявки неизвестен',
                                       'Датированная квитанция решения по лимиту, площадке, времени и причине отказа'),
    'order_outcome_unverified': ('A', 'order_outcome', 'Регистр поручений',
                                  'Исход конкретной заявки неизвестен',
                                  'Fill/reject/cancel по order ID и фактическое количество по каждому исполнению'),
    'order_remainder_unverified': ('A', 'remainder', 'Регистр поручений', 'Судьба остатка заявки неизвестна',
                                    'Квитанция отмены, переноса или исполнения остатка лотов'),
    'filled_lots_or_admissibility_unverified': ('A', 'filled_lots', 'Регистр поручений',
                                               'Исполнение или допустимость противоречат записи',
                                               'Сопоставленные order/fill ID, запрошенные и исполненные лоты'),
    'execution_conflicts_with_halt': ('A', 'trade_status', 'Лента и отчет об исполнении',
                                     'Исполнение противоречит состоянию площадки',
                                     'Состояние и исход по последовательности сообщений на момент сделки'),
    'unfilled_lots_unverified': ('A', 'unfilled_lots', 'Регистр поручений', 'Не подтвержден нулевой fill',
                                 'Полный отчет исполнения или подтвержденный reject/cancel с нулем лотов'),
    'order_side_unverified': ('A', 'side', 'Регистр поручений', 'Неизвестна сторона исполненной сделки',
                             'BUY/SELL на том же order ID в журнале клиента'),
    'terminal_deferred_policy_unverified': ('A', 'deferred_order', 'Правило терминала S01 и реестр поручений',
                                            'Нет доказательства ранее предусмотренной отложенной заявки',
                                            'Исходный order ID, дата исходного поручения и факт переноса политикой'),
    'opening_book_unverified': ('B', 'opening_positions_and_claims', 'Terra B R2 и проверка M06',
                                'Нет книги исследуемого счета на начало окна',
                                'Датированный снимок количеств, денежных остатков, требований и обязательств'),
    'closing_book_unverified': ('B', 'closing_books', 'Terra B R2 и проверка M06',
                                'Нет сверенной книги на конец окна',
                                'Снимок той же книги с оценкой позиций и переходящими расчетами'),
    'pending_orders_unverified': ('A+B', 'pending_orders', 'Терминальный протокол и учет счета',
                                  'Наличие и судьба отложенных поручений неизвестны',
                                  'Регистр переноса, отмены и закрытия отложенных order ID либо подтвержденная полнота и пустой регистр'),
    'book_reconciliation_unverified': ('B', 'reconciliation', 'М06 и условные календари расчетов',
                                       'Нет связки позиции, права, сделки и движения по счету',
                                       'Независимая сверка opening, fills, claims, postings, closing с идентификаторами'),
    'out_of_pool_order_unresolved': ('A+B', 'outside_order', 'Поручение и замороженный состав',
                                     'Поручение по выпуску вне состава не сверено с переносимой книгой',
                                     'Регистр старой позиции, перенос заявки и независимый расчет вне предсигнального пула'),
    'out_of_pool_position_unresolved': ('B', 'outside_position', 'Открытие книги и предсигнальный состав',
                                        'В книге есть удержание вне предсигнального состава',
                                        'Датированная оценка и сверка права/расчета по ранее открытой позиции'),
    'active_positions_unverified': ('B', 'active_positions', 'Книга счета', 'Удержания не подтверждены',
                                     'Позиции с количествами и временем по этому счету'),
    'action_coverage_unverified': ('B', 'action_coverage', 'Yahoo flags, Nasdaq calendar, BZX и NYSE notices',
                                   'Проверенные источники не доказывают полноту корпоративных событий',
                                   'Полные dated Corporate Actions и клиентский action ledger по выпуску и периоду с отчетом исключений'),
    'right_unverified': ('B', 'entitlement', 'Датированные термы дивидендов, обменов и выделений',
                          'Объявленное условие не подтверждает право исследуемого счета',
                          'Позиция до ex, due bills и entitlement/claim ID, либо документированное отсутствие права'),
    'corporate_action_type_unverified': ('B', 'action_identity', 'Флаги поставщика и реестр смен CUSIP',
                                         'Тип действия или иной выпуск под тем же тикером неизвестен',
                                         'Первичное извещение с old/new ID, типом, датой и коэффициентом'),
    'market_primary_venue_conflict': ('A', 'primary_venue', 'Дневная цена и лента закрытия',
                                      'Цена и принт с разными основными площадками',
                                      'Датированный MIC одного выпуска на дату оценки и события принта'),
    'opening_book_after_cutoff': ('B', 'opening_time', 'Снимок книги и решение о первой заявке',
                                  'Снимок получен после входной отсечки',
                                  'Книга на отсечку до первого открытия или более раннего решения'),
    'closing_book_off_boundary': ('B', 'closing_time', 'Снимок книги на конец интервала',
                                  'Снимок относится к другой отсечке',
                                  'Закрывающая книга на то же официальное закрытие основной сессии'),
    'pending_registry_incomplete': ('A+B', 'pending_registry', 'Книга и перенесенные поручения',
                                    'Обязательство по переносу отсутствует в книге',
                                    'Отложенный order ID и связанный журнал на дату закрытия книги'),
    'pending_transfer_unverified': ('A+B', 'pending_transfer', 'Книга и исходный журнал поручений',
                                    'Нет датированной регистрации и переноса поручения на срезе книги',
                                    'Подтверждения регистрации и переноса по тому же account/order ID до отсечки'),
    'entitlement_timing_unverified': ('B', 'right_effective_time', 'Термы и реестр прав',
                                      'Время возникновения права неизвестно или расходится с датой',
                                      'Документированная дата и время возникновения права по событию и счету'),
    'stock_delivery_before_entitlement': ('B', 'stock_delivery', 'Условия события и клиентская поставка',
                                         'Поставка датирована до основания права',
                                         'Поставка после возникновения права или связанное основание досрочной поставки'),
    'cash_posting_before_entitlement': ('B', 'cash_posting', 'Условия события и клиентские проводки',
                                       'Проводка датирована до основания права',
                                       'Клиентская проводка после возникновения права или связанное основание досрочной выплаты'),
    'stock_delivery_unverified': ('B', 'stock_delivery', 'Условия эмитента, DTC и примеры иных счетов',
                                  'Остается неизвестной фактическая поставка и дробное право',
                                  'Клиентская поставка/преобразование с CUSIP, количеством и временем либо подтвержденный перенос требования'),
    'position_continuity_unverified': ('B', 'custody_continuity', 'Переход FRC на OTC под FRCB',
                                        'Не доказано сохранение прежней позиции на счете',
                                        'Та же обыкновенная акция и количество в книге до и после OTC-перехода'),
    'contingent_disposition_unverified': ('B', 'contingent_claim', 'Условия ABMD CVR и WBA DAP',
                                           'Окончательная выплата по самостоятельному условному праву неизвестна',
                                           'Связанный CVR/DAP claim ID и доказательство окончательной суммы либо прекращения без выплаты'),
    'cash_posting_unverified': ('B', 'cash_posting', 'Эмитент, KRS и условный расчет',
                                'Фактическая проводка того же счета отсутствует или не связана с правом',
                                'Posted_at, сумма и удержания по claim/transaction ID или подтвержденное непогашенное требование'),
    'cash_availability_unverified': ('B', 'cash_availability', 'Terra B и календарь CNS',
                                     'Сроки эмитента и договорные даты не подтверждают покупательную способность',
                                     'Датированная запись available_at по тому же account и claim ID'),
    'trade_settlement_unverified': ('B', 'settlement', 'Календарь T+2/T+1 и реестр счета',
                                    'План расчета не подтверждает расчет сделки',
                                    'Settlement ID и settled_at по конкретному исполнению'),
    'trade_settlement_chronology_invalid': ('B', 'settlement_date', 'Календарь T+2/T+1 и реестр счета',
                                             'Дата расчета предшествует сделке или стандартному сроку',
                                             'Фактический settled_at по исполнению и документ об особом расчете при отклонении'),
    'sale_cash_availability_unverified': ('B', 'sale_cash_availability', 'Правило S04 и фактический учет кассы',
                                          'Доступность выручки подтверждается после фактического расчета',
                                          'Проводка/settled_at и подтверждение available_at после допустимого открытия'),
}


class Output:
    def __init__(self):
        self.payload = {}
        self.tables = {}

    def add(self, name, row):
        if name not in self.tables:
            binary = io.BytesIO()
            encoder = gzip.GzipFile(fileobj=binary, mode='wb', filename='', mtime=0) if name.endswith('.gz') else binary
            stream = io.TextIOWrapper(encoder, encoding='utf-8', newline='')
            writer = csv.DictWriter(stream, fieldnames=list(row), lineterminator='\n')
            writer.writeheader()
            self.tables[name] = (binary, encoder, stream, writer)
        self.tables[name][3].writerow(row)

    def finish(self):
        for name, (binary, encoder, stream, _) in self.tables.items():
            stream.flush()
            if encoder is not binary:
                encoder.close()
            self.payload[name] = binary.getvalue()
        return self.payload


def presignal_pools(rosters, months):
    _, source, _ = cfo.run(cfo.SOURCES)
    accounts = pd.read_csv(io.StringIO(source), dtype=str, usecols=[*joint.KEY, 'status'])
    accounts = accounts.set_index(joint.KEY, verify_integrity=True)
    anchors = pd.read_parquet(joint.ANCHORS, columns=[*joint.KEY, 'signal_nominal_and_window'])
    anchors = anchors.set_index(joint.KEY, verify_integrity=True)
    require(set(accounts.index) == set(anchors.index), 'Множества CFO и номинальной базы разошлись')
    current = accounts.join(anchors, validate='one_to_one')
    populations = {}
    for signal, group in current.groupby(level='signal_date', sort=True):
        group = group.droplevel('signal_date')
        require(set(group.index) == rosters[signal].keys() and not group.isna().any().any(),
                f'Реестр раннего сигнала расходится {signal}')
        populations[signal] = set(group.index[group.status.eq('observed_asof_in_saved_snapshot')
                                             & group.signal_nominal_and_window])
    late = pd.read_parquet(ROOT / previous.LATE_CANDIDATES,
                           columns=['signal_date', 'security_id', 'ticker', 'joint_cfo_and_nominal_253'])
    require(not late.duplicated(['signal_date', 'security_id']).any() and not late.isna().any().any(),
            'Пустой или повторный поздний ключ')
    for signal, group in late.groupby('signal_date', sort=True):
        ids = group.set_index('security_id', verify_integrity=True)
        require(signal not in populations and ids.ticker.to_dict() == rosters[signal], 'Поздний состав S02 расходится')
        populations[signal] = set(ids.index[ids.joint_cfo_and_nominal_253])
    require(list(populations) == list(months) and all(
        len(ids) == int(months[signal]['conditional_cfo_and_nominal_signal'])
        for signal, ids in populations.items()), 'Предсигнальная ширина разошлась')
    return populations


def check_october(transfer, pools, markets, prices):
    receipt, tables = accepted_october.calculate(transfer)
    for name, body in tables.items():
        require((accepted_october.HERE / 'result' / name).read_bytes() == body,
                f'Не совпал принятый октябрьский файл {name}')
    roster = sorted(pools[OCTOBER])
    require(sha256(''.join(f'{key}\n' for key in roster).encode()).hexdigest() == receipt['pre_signal_ids_sha256'],
            'Не совпал состав октября по ключам')
    keys = {f'I{idx:03}': issue for idx, issue in enumerate(roster, 1)}
    rows = csv.DictReader(io.StringIO(tables['sessions.csv'].decode()))
    counts = Counter()
    for row in rows:
        day, issue = row['session'], keys[row['issue']]
        key = (OCTOBER, issue, day)
        counts['cells'] += 1
        if row['daily_price'] == 'primary_cta':
            require(prices.get(key, {}).get('price') == 'cta_primary_raw', f'Не совпало закрытие CTA {key}')
        elif row['daily_price'] == 'diagnostic_fund_archive':
            candidate = prices.setdefault(key, {})
            require(candidate.get('price') != 'cta_primary_raw', f'Противоречие ценовых источников {key}')
            candidate.update(price='october_diagnostic', source='accepted_october_fund_archive')
        if row['phase'] in {'entry', 'exit'}:
            observed = markets.get(key, {})
            require(bool(observed.get('print_ref')) == (row['market_print'] == 'observed')
                    and (observed.get('trade_status') == 'not_halted')
                    == (row['trade_status'] == 'not_halted_before_print'), f'Не совпала граница октября {key}')
            counts['boundary_keys'] += 1
    require(counts == {'cells': 7199, 'boundary_keys': 626}, 'Неполный октябрьский расчет')
    return {'receipt_sha256': sha256(tables['receipt.json']).hexdigest(), 'issues': len(keys), **counts,
            'events': sum(receipt['rights']['count_by_phase'].values()), 'strict_paths': receipt['intersections']['strict_paths']}


def matrix(windows, evidence, historical, width):
    out = Output()
    all_ids = sorted({issue for window in windows for issue in window.issues}
                     | {row['issue'] for row in evidence.events.values() if row['issue']}
                     | {row['successor_issue'] for row in evidence.events.values() if row.get('successor_issue')})
    identity = {key: f'U{idx:04}' for idx, key in enumerate(all_ids, 1)}
    event_refs = {key: f'E{idx:05}' for idx, key in enumerate(sorted(evidence.events), 1)}
    gaps = defaultdict(set)
    reason_counts = Counter()
    daily_counts = Counter()
    window_rows = []
    boundary_counts = defaultdict(Counter)

    def gap(signal, day, issue, scope, reason, event, source):
        require(reason in RULES, f'Не описан блокер {reason}')
        gaps[day, issue, scope, reason, event, source].add(signal)
        reason_counts[reason] += 1

    for window in windows:
        signal = window.signal
        book = evidence.books.get(signal, {})
        paths, result = summarize_window(window, evidence, width=width)
        old = historical[signal]
        scope = 'MODEL/' + signal
        scoped_book = book_action_reasons(window, evidence)
        for day, reason, event in scoped_book:
            gap(signal, day, '', scope, reason, event_refs.get(event, ''),
                evidence.events[event]['source'] if event else '')
        cohorts = Counter()
        for issue in window.issues:
            day_rows, failures = paths[issue]
            issue_ref = identity[issue]
            by_day = {row['session']: row for row in day_rows}
            common = sorted({reason for _, reason, _ in failures if reason in BOOK_GAPS})
            reasons = sorted({reason for _, reason, _ in failures})
            out.add('issues.csv.gz', {
                'signal': signal, 'issue': issue_ref, 'strict': not failures,
                'account_scope': scope, 'book_gaps': '|'.join(common), 'reasons': '|'.join(reasons),
            })
            for day, reason, event in failures:
                row = by_day.get(day, {})
                source = (evidence.events[event]['source'] if event else
                          row.get('price_source', '') if reason in PRICE_GAPS else
                          row.get('correction_source', '') if reason == 'correction_chain_unverified'
                          else row.get('market_source', ''))
                gap(signal, day, '' if reason in BOOK_GAPS else issue_ref, scope if reason in BOOK_GAPS else '',
                    reason, event_refs.get(event, ''), source)

            for row in day_rows:
                output = dict(row)
                output['reasons'] = '|'.join(row['reasons'])
                out.add('sessions.csv.gz', {'signal': signal, 'issue': issue_ref, **output})
                daily_counts[row['daily_price']] += 1
                if row['phase'] in {'entry', 'exit', 'terminal'}:
                    counts = boundary_counts[row['session']]
                    counts['scope_links'] += 1
                    counts['print_status_links'] += (row['market_print'] == 'observed'
                                                    and row['trade_status'] == 'not_halted')
                    counts['crossstats_links'] += row['crossstats'] is True
                    counts['calendar_order_scope_links'] += row['phase'] != 'terminal'
            for event_id in evidence.event_links.get((signal, issue), ()):
                event = evidence.events[event_id]
                proof = evidence.actions.get((book.get('account'), event_id), {})
                state, action_reasons = action_state(event, proof, window.sessions[-1], window.closing_at)
                phase = ('incoming' if event['effective'] < window.sessions[0] else
                         'on_exit' if event['effective'] == window.sessions[-1] else
                         'after_exit_control' if event['effective'] > window.sessions[-1] else 'inside')
                out.add('event_links.csv.gz', {
                    'signal': signal, 'issue': issue_ref, 'event': event_refs[event_id], 'account_scope': scope,
                    'phase': phase, 'scheduled_after_exit': event.get('scheduled_pay', '') > window.sessions[-1],
                    'entry_purchase_rule': ('requires_earlier_entitlement' if event['kind'] == 'dividend'
                                            and event['effective'] <= window.sessions[0] else 'review_terms'),
                    **state, 'reasons': '|'.join(action_reasons),
                })
                cohorts['linked_events'] += 1

        for event_id in evidence.account_event_links.get(signal, ()):
            event = evidence.events[event_id]
            proof = evidence.actions.get((book.get('account'), event_id), {})
            state, action_reasons = action_state(event, proof, window.sessions[-1], window.closing_at)
            out.add('event_links.csv.gz', {
                'signal': signal, 'issue': '', 'event': event_refs[event_id], 'account_scope': scope,
                'phase': 'possible_predecessor', 'scheduled_after_exit': event.get('scheduled_pay', '') > window.sessions[-1],
                'entry_purchase_rule': 'review_terms', **state, 'reasons': '|'.join(action_reasons),
            })

        seen = {key: result[key] for key in ('entry_print_status', 'exit_print_status', 'both_print_status')}
        window_rows.append({
            'signal': signal, 'entry': window.sessions[0], 'end': window.sessions[-1],
            'diagnostic_terminal': window.terminal, 'issues': len(window.issues), 'sessions': len(window.sessions),
            'historical_primary_cta_paths': int(old['full_daily_same_venue']),
            'keyed_primary_price_paths': result['primary_price_paths'], **seen,
            'event_links': cohorts['linked_events'], 'account_event_links': len(evidence.account_event_links.get(signal, ())),
            'minimum_width': width, 'registered_orders': result['registered_orders'], 'strict_paths': result['strict_paths'],
            'width_pass': result['width_pass'], 'account_complete': result['account_complete'],
            'data_verdict': result['verdict'], 'interval_admitted': result['admitted'],
            'published_strict_paths': old['strict_execution_cash_paths_in_issued_release'],
            'account_scope': scope,
        })

    for row in window_rows:
        out.add('by_window.csv', row)
    for day, group in sorted(boundary_counts.items()):
        out.add('boundaries.csv', {'session': day, **group})
    for key, event in sorted(evidence.events.items()):
        out.add('events.csv.gz', {
            'event': event_refs[key], 'issue': identity.get(event['issue'], ''),
            'successor_issue': identity.get(event.get('successor_issue'), ''),
            'effective': event['effective'], 'scheduled_pay': event['scheduled_pay'], 'kind': event['kind'],
            'record_date': event.get('record_date', ''),
            'distribution_date': event.get('distribution_date', ''),
            'regular_trading_date': event.get('regular_trading_date', ''),
            'known_timing': event.get('known_timing', ''),
            'control_id': event.get('control_id', ''),
            'needs_stock': event['needs_stock'], 'needs_cash': event['needs_cash'], 'source': event['source'],
        })
    for day, row in sorted(evidence.settlements.items()):
        out.add('standard_settlement.csv', {'trade_date': day, **row})
    gap_signals = defaultdict(set)
    gap_counts = Counter()
    for (day, issue, scope, reason, event, source), signals in sorted(gaps.items()):
        out.add('gap_keys.csv.gz', {
            'date': day, 'issue': issue, 'account_scope': scope, 'event': event, 'reason': reason,
            'observed_source': source, 'intervals_affected': len(signals), 'signals': '|'.join(sorted(signals)),
        })
        gap_signals[reason].update(signals)
        gap_counts[reason] += 1
    for reason, signals in sorted(gap_signals.items()):
        team, field_name, source, cause, required = RULES[reason]
        out.add('gap_groups.csv', {
            'reason': reason, 'terra': team, 'required_field': field_name, 'checked_source': source, 'cause': cause,
            'record_to_clear': required, 'intervals_affected': len(signals), 'keys': gap_counts[reason],
        })

    hashes = {
        'security_key_order_sha256': sha256(''.join(f'{key}\n' for key in all_ids).encode()).hexdigest(),
        'event_key_order_sha256': sha256(''.join(f'{key}\n' for key in sorted(evidence.events)).encode()).hexdigest(),
    }
    return out, window_rows, {'daily_states': daily_counts, 'gap_keys': len(gaps), **hashes}


def calculate(transfer, *, cta_dirs=(), confirmations=None, confirmation_sha=None):
    from .market import load_market
    from .synthetic import run as synthetic_control

    manifest = json.loads(FROZEN_MANIFEST.read_bytes())
    for name, fingerprint in manifest['base_files_sha256'].items():
        require(hash_file(ROOT / name) == fingerprint, f'Изменился базовый вход {name}')
    freeze, months, rosters = monthly.frozen_rosters(ROOT)
    schedules, _ = previous.schedules_from_calendar(months)
    pools = presignal_pools(rosters, months)
    days = {day for schedule in schedules.values() for day in schedule}
    boundaries = {day for schedule in schedules.values() for day in (schedule[0], schedule[-1])}
    totals = (len(schedules), len(boundaries), len(days), sum(map(len, pools.values())),
              sum(len(schedules[signal]) * len(pools[signal]) for signal in schedules))
    require(totals == (48, 49, 1004, 14609, 319880), 'Изменилась структурная заморозка')
    terminal = next(reversed(schedules))
    exchange = xcals.get_calendar('XNYS')
    windows = [Window(signal, tuple(schedule), tuple(sorted(pools[signal])), signal == terminal,
                      exchange.session_close(schedule[-1]).isoformat())
               for signal, schedule in schedules.items()]
    prices, markets, market_audit = load_market(ROOT, transfer, schedules, rosters, pools, cta_dirs=cta_dirs)
    accepted = check_october(transfer, pools, markets, prices)
    events, links, schedule, corporate_audit = load_corporate(ROOT, transfer, schedules, rosters, pools)
    book_links = corporate_audit.pop('account_event_links')
    source = Evidence(prices, markets, events, links, schedule, book_links)
    extra = load_confirmations(confirmations, confirmation_sha, source, windows)
    historical = {row['signal']: row for row in read_csv(COMPLETION / 's01_48_source_admission/by_month.csv')}
    output, rows, audit = matrix(windows, source, historical, freeze['minimum_primary_width'])
    payload = output.finish()
    synthetic = synthetic_control()
    payload['synthetic.json'] = (json.dumps(synthetic, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    summary = {
        'base_revision': BASE, 'task_revision': TASK, 'intervals': totals[0], 'boundaries': totals[1],
        'sessions': totals[2], 'signal_issue_keys': totals[3], 'session_keys': totals[4], **audit,
        'published_strict_intervals': sum(int(row['published_strict_paths']) >= freeze['minimum_primary_width']
                                          for row in rows),
        'historical_cta_full_paths': sum(row['historical_primary_cta_paths'] for row in rows),
        'keyed_primary_price_paths': sum(row['keyed_primary_price_paths'] for row in rows),
        'strict_paths': sum(row['strict_paths'] for row in rows),
        'zero_confirmed_market_boundaries': sum(not row['entry_print_status'] and not row['exit_print_status'] for row in rows),
        'one_confirmed_market_boundary': sum(bool(row['entry_print_status']) != bool(row['exit_print_status']) for row in rows),
        'confirmed_market_both_boundaries': sum(bool(row['entry_print_status']) and bool(row['exit_print_status']) for row in rows),
        'width_pass_intervals': sum(row['width_pass'] for row in rows),
        'account_complete_intervals': sum(row['account_complete'] for row in rows),
        'admitted_intervals': sum(row['interval_admitted'] for row in rows),
        'strict_minimum_width': freeze['minimum_primary_width'], 'diagnostic_width': freeze['fallback_width'],
        'minimum_common_intervals': freeze['minimum_common_completed_months'],
        'commission_bps_per_side': freeze['execution_fee_bps_per_side'],
        'october_replay': accepted, 'market_inputs': market_audit, 'corporate_inputs': corporate_audit,
        'terminal': {**rows[-1], 'calendar_exit_order': 'not_scheduled', 'forced_liquidation': False,
                     'settlement_if_previously_scheduled_trade': schedule[rows[-1]['end']]},
        'synthetic_width_sequence': synthetic['strict_width_sequence'],
        'extra_evidence_sha256': extra, 'strategy_outcomes_read': False,
        'manifest_sha256': hash_file(FROZEN_MANIFEST),
        'versions': {name: version(name) for name in ('exchange_calendars', 'pandas', 'pyarrow', 'requests', 'scipy')}
        | {'python': platform.python_version()},
        'output_sha256': {name: sha256(body).hexdigest() for name, body in payload.items()},
    }
    payload['receipt.json'] = (json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    return summary, payload


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--transfer', type=Path, required=True)
    parser.add_argument('--cta', type=Path, action='append', default=[])
    parser.add_argument('--confirmations', type=Path)
    parser.add_argument('--confirmations-sha256')
    parser.add_argument('--out', type=Path, default=HERE / 'result')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    require(args.confirmations is None or not args.out.resolve().is_relative_to((HERE / 'result').resolve()),
            'Новые подтверждения требуют отдельного каталога результата')
    summary, payload = calculate(args.transfer, cta_dirs=tuple(args.cta), confirmations=args.confirmations,
                                 confirmation_sha=args.confirmations_sha256)
    if not args.check:
        args.out.mkdir(parents=True, exist_ok=True)
    for name, body in payload.items():
        file = args.out / name
        if args.check:
            require(file.read_bytes() == body, f'Изменилась таблица {name}')
        else:
            file.write_bytes(body)
    print(f"{summary['admitted_intervals']}/{summary['intervals']} admitted, "
          f"{summary['strict_paths']} strict paths, {summary['account_complete_intervals']} completed books")


if __name__ == '__main__':
    main()
