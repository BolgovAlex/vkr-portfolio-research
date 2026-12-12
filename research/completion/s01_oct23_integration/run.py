"""Пересчитать строгий допуск S01 для одного замороженного интервала."""

from argparse import ArgumentParser
from collections import Counter
from contextlib import ExitStack
import csv
from decimal import Decimal
from hashlib import file_digest, sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pandas as pd

from research.completion.s01_oct23.prices_audit import daily_inputs
from tools.data_foundation import m02_reserved_cfo_crosscheck as cfo
from tools.data_foundation import m02_reserved_join as joint
from tools.stage_close.s03 import ROOT

from .rights import ACCOUNT_CRITERIA, csv_rows, index_rows, require, review_events, review_settlements


HERE = Path(__file__).resolve().parent
COMPLETION = HERE.parent
MANIFEST = HERE / 'manifest.json'
SCHEDULE = 'research/completion/s01_48_source_admission/price_calendar.json'
TRADING = 'data/long_history/market/sessions.csv'
PRESIGNAL_TICKERS = 'research/completion/m02_reserved_quotes/signal_coverage.parquet'
A_NAME = 'S01_A_2026-12-12_draft'
B_NAME = 'S01_B_2026-12-12_R2'
PRICES_NAME = 'VKR_S01_OCT23_FUND_PRICE_SOURCES_2026-11-30.zip'
SESSION = '2023-09-29'
ENTRY = '2023-10-02'
EXIT = '2023-11-01'


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def verify_files(folder, manifest):
    for name, fingerprint in manifest.items():
        require(digest(folder / name) == fingerprint, f'Изменился SHA-256 {name}')


def read_terra_b(transfer, stack, manifest):
    folder = transfer / 'output' / B_NAME
    path = folder.with_suffix('.zip')
    require(folder.is_dir() or path.is_file(), f'Вход B R2 отсутствует: {folder} или {path}')
    if path.is_file():
        require(digest(path) == manifest['archive_sha256'], f'Изменился архив {path}')
        archive = stack.enter_context(ZipFile(path))
        names = [entry.filename.removeprefix(B_NAME + '/') for entry in archive.infolist() if not entry.is_dir()]
        require(len(names) == len(set(names)) == manifest['archived_files'], 'Изменился состав архива B R2')

        def read(name):
            return archive.read(f'{B_NAME}/{name}')

        if folder.is_dir():
            local = {item.relative_to(folder).as_posix() for item in folder.rglob('*') if item.is_file()}
            require(local == set(names), 'Состав каталога B R2 отличается от ZIP')
            for name in sorted(local):
                require(digest(folder / name) == sha256(read(name)).hexdigest(), f'Каталог B отличается: {name}')
    else:
        def read(name):
            return (folder / name).read_bytes()

    for name, fingerprint in manifest['files'].items():
        require(sha256(read(name)).hexdigest() == fingerprint, f'Изменился вход B {name}')
    inputs = json.loads(read('input_manifest.json')) + json.loads(read('source_manifest.json'))
    for entry in inputs:
        if entry.get('path'):
            body = read(entry['path'])
            require((len(body), sha256(body).hexdigest()) == (entry['bytes'], entry['sha256']),
                    f"Изменился снимок B {entry['path']}")
    return read


def frozen_roster():
    _, cfo_csv, _ = cfo.run(cfo.SOURCES)
    selected = pd.read_csv(io.StringIO(cfo_csv), dtype=str, usecols=[*joint.KEY, 'status'])
    selected = selected.loc[selected.signal_date.eq(SESSION)].set_index(joint.KEY, verify_integrity=True)
    filters = [('signal_date', '==', SESSION)]
    anchors = pd.read_parquet(joint.ANCHORS, columns=[*joint.KEY, 'signal_nominal_and_window'], filters=filters)
    anchors = anchors.set_index(joint.KEY, verify_integrity=True)
    tickers = pd.read_parquet(ROOT / PRESIGNAL_TICKERS, columns=[*joint.KEY, 'ticker'], filters=filters)
    tickers = tickers.set_index(joint.KEY, verify_integrity=True)
    require(set(selected.index) == set(anchors.index) == set(tickers.index) and len(selected) == 437,
            'Состав S02, CFO и номинальный слой на сигнале разошлись')
    joined = tickers.join(selected, validate='one_to_one').join(anchors, validate='one_to_one')
    require(not joined.isna().any().any() and not joined.ticker.duplicated().any(),
            'Пустое или неоднозначное предсигнальное поле')
    eligible = joined.status.eq('observed_asof_in_saved_snapshot') & joined.signal_nominal_and_window
    roster = joined.loc[eligible, 'ticker'].droplevel('signal_date').to_dict()
    require(len(roster) == 313, 'Изменился состав на сигнале')
    return roster


def calendars():
    schedule = json.loads((ROOT / SCHEDULE).read_bytes())['sessions_by_signal'][SESSION]
    market_days = pd.read_csv(ROOT / TRADING, usecols=['date'], dtype=str).date
    dates = market_days.loc[market_days.between(SESSION, '2023-11-06')].to_list()
    require(len(schedule) == 23 and schedule[0] == ENTRY and schedule[-1] == EXIT
            and dates[:1] == [SESSION] and [day for day in dates if ENTRY <= day <= EXIT] == schedule,
            'Изменился календарь окна')
    return dates, schedule


def market_rows(a, roster):
    rows = csv_rows((a / 'output/issue_sessions.csv').read_bytes())
    index = index_rows(rows, 'security_id', 'session_date')
    require(index.keys() == {(issue, day) for issue in roster for day in (ENTRY, EXIT)},
            'Ключи Terra A отличаются от замороженного состава и двух границ')
    for (issue, _), row in index.items():
        require(row['signal_date'] == SESSION and row['ticker_signal'] == roster[issue],
                'Сигнал или датированный тикер Terra A расходится')
        require(row['order_execution'] == 'unknown', 'Пакет A вышел за пределы рыночной ленты')
    return index


def price_grid(price_archive, stack, roster, dates):
    symbols = {
        issue: 'FI' if issue == 'CUSIP.337738108' else 'BRK.B' if issue == 'CUSIP.084670702' else ticker
        for issue, ticker in roster.items()
    }
    require(len(set(symbols.values())) == len(roster), 'Символ CTA неоднозначен')
    holder = Path(stack.enter_context(TemporaryDirectory(prefix='s01-cta-')))
    with ZipFile(price_archive) as archive:
        for day in [SESSION, *dates]:
            name = f"CTA.Summary.EODSUM.{day.replace('-', '')}.csv"
            (holder / name).write_bytes(archive.read(f'cta/{name}'))
    tables, _ = daily_inputs(holder, [SESSION, *dates], set(symbols.values()))
    diagnostics = index_rows(csv_rows((COMPLETION / 's01_oct23_fund_prices/without_cta.csv').read_bytes()),
                             'security_id', 'date')
    return tables, symbols, diagnostics


def boundary(row, cta_close):
    cta = row['cta_valuation_price_usd']
    require((Decimal(cta) if cta else None) == cta_close, 'CTA и Terra A расходятся на границе')
    price = row['market_trade_price_usd']
    confirmed_print = (
        row['listing_venue'] == 'NYSE' and row['market_trade_condition'] == '6'
        and bool(row['market_trade_ids'] and row['market_trade_time_et'] and row['nyse_trades_sha256'])
        and int(row['market_trade_volume'] or 0) > 0
        and bool(price) and Decimal(price) == cta_close
    )
    confirmed_status = (
        confirmed_print and row['market_status_before_print'] == 'not_halted'
        and bool(row['market_status_time_et'])
        and row['market_status_time_et'] < row['market_trade_time_et']
        and int(row['market_status_symbol_sequence']) < int(row['market_trade_symbol_sequence'])
    )
    return {
        'listing': 'dated' if row['listing_venue'] else 'unverified',
        'market_print': 'observed' if confirmed_print else 'unverified',
        'trade_status': 'not_halted_before_print' if confirmed_status else 'unverified',
        'order_execution': 'unverified',
        'correction_chain': 'sampled_incomplete' if confirmed_print else 'unverified',
        'positive_crossstats': int(row['nasdaq_cross_volume'] or 0) > 0,
    }


def boundary_reasons(phase, evidence):
    criteria = (
        ('listing', 'dated', 'listing_unverified'),
        ('market_print', 'observed', 'print_missing'),
        ('trade_status', 'not_halted_before_print', 'status_missing'),
        ('order_execution', 'confirmed', 'order_unverified'),
    )
    reasons = [f'{phase}_{suffix}' for field, expected, suffix in criteria if evidence[field] != expected]
    if evidence['market_print'] == 'observed' and evidence['correction_chain'] != 'confirmed':
        reasons.append(f'{phase}_correction_chain_incomplete')
    return reasons


def check_market(issues, keys, dates, a_rows, tables, symbols, diagnostics):
    scheduled = {
        'listing': 'not_required', 'market_print': 'not_required', 'trade_status': 'not_required',
        'order_execution': 'not_scheduled', 'correction_chain': 'not_required', 'positive_crossstats': '',
    }
    daily, aggregates = [], {}
    for security in sorted(issues):
        issue = keys[security]
        by_date = {}
        for day in dates:
            primary = tables[day][symbols[security]]['cta_primary_close_usd']
            cta_close = Decimal(str(primary)) if primary is not None else None
            alternate = diagnostics.get((security, day))
            diagnostic = alternate is not None and alternate['archive_within_5bp'] == 'True'
            require(not (cta_close is not None and alternate is not None), 'CTA и старая сетка диагностики расходятся')
            price_status = 'primary_cta' if cta_close is not None else 'diagnostic_fund_archive' if diagnostic else 'missing'
            phase = 'entry' if day == ENTRY else 'exit' if day == EXIT else 'hold'
            trade = boundary(a_rows[(security, day)], cta_close) if phase != 'hold' else scheduled
            reasons = [] if price_status == 'primary_cta' else ['primary_daily_mark_missing']
            if phase != 'hold':
                reasons += boundary_reasons(phase, trade)
            by_date[day] = {'issue': issue, 'session': day, 'phase': phase, 'daily_price': price_status,
                            **trade, 'reasons': '|'.join(reasons)}
        daily.extend(by_date.values())
        aggregates[issue] = by_date
    return daily, aggregates


def strict_path_reasons(primary_complete, entry, exit_, account):
    reasons = [] if primary_complete else ['primary_daily_path_incomplete']
    reasons.extend(boundary_reasons('entry', entry))
    reasons.extend(boundary_reasons('exit', exit_))
    for field, reason in ACCOUNT_CRITERIA.items():
        applicable = field != 'model_stock_delivery' or account[field] != 'not_applicable'
        if applicable and account[field] != 'confirmed':
            reasons.append(reason)
    return reasons


def check_paths(daily_by_issue, dividends, transitions, dates, settlement):
    rights_by_issue = {}
    for row in [*dividends, *transitions]:
        key = row.get('issue') or row['target_issue']
        if key:
            rights_by_issue.setdefault(key, []).append(row)
    event_counts = Counter(row['issue'] for row in dividends)
    transition_counts = Counter(row['target_issue'] for row in transitions if row['target_issue'])
    settlement_confirmed = all(settlement[day]['model_settlement'] == 'confirmed' for day in (ENTRY, EXIT))
    paths, coverage = [], {}
    for issue, rows in daily_by_issue.items():
        entry, exit_ = rows[ENTRY], rows[EXIT]
        primary_days = [day for day in dates if rows[day]['daily_price'] == 'primary_cta']
        absent = [day for day in dates if rows[day]['daily_price'] == 'missing']
        possible_rights = rights_by_issue.get(issue, [])

        def account_status(field):
            confirmed = possible_rights and all(row[field] == 'confirmed' for row in possible_rights)
            return 'confirmed' if confirmed else 'unverified'

        deliveries = [row['stock_delivery'] for row in possible_rights if row['stock_delivery'] != 'not_applicable']
        delivery_status = 'confirmed' if all(value == 'confirmed' for value in deliveries) else 'unverified'
        account = {
            'opening_book': 'unverified',
            'action_coverage': 'incomplete',
            'model_entitlement': account_status('model_entitlement'),
            'model_stock_delivery': delivery_status if deliveries else 'not_applicable',
            'model_postings': account_status('cash_posting'),
            'model_cash_availability': account_status('cash_availability'),
            'model_trade_settlement': 'confirmed' if settlement_confirmed else 'unverified',
        }
        reasons = strict_path_reasons(len(primary_days) == len(dates), entry, exit_, account)

        def observed(row):
            return row['market_print'] == 'observed' and row['trade_status'] == 'not_halted_before_print'

        paths.append({
            'issue': issue, 'primary_sessions': len(primary_days),
            'diagnostic_only_sessions': len(dates) - len(primary_days) - len(absent),
            'missing_all_price_sessions': len(absent),
            'nonprimary_dates': '|'.join(day for day in dates if day not in primary_days),
            'unpriced_dates': '|'.join(absent),
            'entry_print_and_status': observed(entry), 'exit_print_and_status': observed(exit_),
            'both_boundary_orders': all(row['order_execution'] == 'confirmed' for row in (entry, exit_)),
            'dividend_events': event_counts[issue], 'contingent_successor_events': transition_counts[issue],
            **account, 'strict_path': not reasons, 'reasons': '|'.join(reasons),
        })

    for label, meets in (
        ('complete_primary_daily_path', lambda row: row['primary_sessions'] == len(dates)),
        ('complete_diagnostic_or_primary_path', lambda row: not row['missing_all_price_sessions']),
        ('entry_print_and_status', lambda row: row['entry_print_and_status']),
        ('exit_print_and_status', lambda row: row['exit_print_and_status']),
        ('primary_daily_and_entry', lambda row: row['primary_sessions'] == len(dates) and row['entry_print_and_status']),
        ('primary_daily_and_both_boundaries', lambda row: (
            row['primary_sessions'] == len(dates) and row['entry_print_and_status'] and row['exit_print_and_status']
        )),
        ('both_boundary_orders', lambda row: row['both_boundary_orders']),
        ('strict_paths', lambda row: row['strict_path']),
    ):
        coverage[label] = sum(meets(row) for row in paths)
    return paths, coverage


def encode_csv(rows):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def calculate(transfer):
    manifest = json.loads(MANIFEST.read_bytes())
    verify_files(ROOT, manifest['base_files'])
    verify_files(transfer / A_NAME, manifest['terra_a'])
    price_archive = transfer / PRICES_NAME
    require(digest(price_archive) == manifest['price_archive_sha256'], 'Изменился архив дневных цен')
    a = transfer / A_NAME

    a_sources = json.loads((a / 'sources.json').read_bytes())
    require(a_sources['revision'] == manifest['base_revision'], 'Изменилась ревизия пакета A')
    for name, source in a_sources['files'].items():
        item = a / 'inputs' / name
        require((item.stat().st_size, digest(item)) == (source['bytes'], source['sha256']), f'Изменился вход A {name}')

    roster = frozen_roster()
    keys = {security: f'I{number:03d}' for number, security in enumerate(sorted(roster), start=1)}
    trading, dates = calendars()
    with ExitStack() as stack:
        b = read_terra_b(transfer, stack, manifest['terra_b'])
        b_roster = csv_rows(b('inputs/research/completion/s01_oct23/rights_by_issue.csv'))
        b_index = index_rows([row for row in b_roster if row['joint_candidate'] == 'True'], 'security_id')
        require({identity: row['ticker'] for (identity,), row in b_index.items()} == roster,
                'Диагностический состав Terra B отличается от предсигнального')
        a_rows = market_rows(a, roster)
        daily, daily_by_issue = check_market(roster, keys, dates, a_rows, *price_grid(price_archive, stack, roster, dates))
        frozen_settlement = csv_rows((COMPLETION / 'm06_settlement_extension/trade_dates.csv').read_bytes())
        settlement = review_settlements(b, trading, SESSION, dates, frozen_settlement)
        dividends, transitions, rights = review_events(b, roster, keys, COMPLETION, ENTRY, EXIT, settlement)

    paths, coverage = check_paths(daily_by_issue, dividends, transitions, dates, settlement)
    artifacts = {name: encode_csv(rows) for name, rows in (
        ('sessions.csv', daily), ('issues.csv', paths), ('dividends.csv', dividends),
        ('transitions.csv', transitions), ('settlement.csv', list(settlement.values())),
    )}
    protocol = json.loads((COMPLETION / 'm06_freeze/protocol.json').read_bytes())['reserved']
    counts = {
        day: {
            'primary_daily_marks': sum(row['daily_price'] == 'primary_cta' for row in daily if row['session'] == day),
            'prints': sum(row['market_print'] == 'observed' for row in daily if row['session'] == day),
            'confirmed_status': sum(row['trade_status'] == 'not_halted_before_print' for row in daily if row['session'] == day),
            'confirmed_orders': sum(row['order_execution'] == 'confirmed' for row in daily if row['session'] == day),
            'positive_crossstats': sum(row['positive_crossstats'] is True for row in daily if row['session'] == day),
        } for day in (ENTRY, EXIT)
    }
    receipt = {
        'base_revision': manifest['base_revision'],
        'scope': {'signal': SESSION, 'entry': ENTRY, 'exit': EXIT, 'sessions': len(dates), 'issues': len(roster)},
        'pre_signal_ids_sha256': sha256(''.join(f'{key}\n' for key in sorted(roster)).encode()).hexdigest(),
        'boundary_counts': counts, 'boundary_keys_checked': len(a_rows),
        'daily_cells': dict(Counter(row['daily_price'] for row in daily)),
        'intersections': coverage, 'rights': rights,
        'strict_minimum_width': protocol['minimum_primary_width'],
        'diagnostic_fallback_width': protocol['fallback_width'],
        'reserved_minimum_intervals': protocol['minimum_common_completed_months'],
        'commission_bps_per_side': protocol['execution_fee_bps_per_side'],
        'interval_admitted': coverage['strict_paths'] >= protocol['minimum_primary_width'],
        'strategy_outcomes_read': False,
        'input_manifest_sha256': digest(MANIFEST),
        'output_sha256': {name: sha256(body).hexdigest() for name, body in artifacts.items()},
    }
    artifacts['receipt.json'] = (json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    return receipt, artifacts


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--transfer', type=Path, required=True, help='Папка передачи на Mac')
    parser.add_argument('--check', action='store_true', help='Сравнить производные таблицы и квитанцию побайтово')
    args = parser.parse_args()
    receipt, calculated = calculate(args.transfer)
    for name, payload in calculated.items():
        path = HERE / 'result' / name
        if args.check:
            require(path.read_bytes() == payload, f'Изменилась производная таблица {name}')
        else:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(payload)
    paths = receipt['intersections']['strict_paths']
    status = 'admitted' if receipt['interval_admitted'] else 'not_admitted'
    print(f'{status} {paths}/{receipt["scope"]["issues"]} issues, 1 interval checked')


if __name__ == '__main__':
    main()
