"""Audit 2019 off-roster sales with dated identities and one FAST volume supplement."""

import argparse
import csv
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

from research.mop_dynamic_policy.transfer_inputs_2019 import run as readiness
from research.mop_dynamic_policy.transfer_successor_2019 import run as successor
from tools.data_foundation.s04_status_coverage import volume_rows
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
BASELINE = readiness.HERE / 'result.json'
SOURCES = HERE / 'sources.json'
PROTOCOL = HERE / 'PROTOCOL.md'
MOVES = successor.identity_receipt.MOVES
PINNED = {
    BASELINE: '8a79d3056e8fdbc64796070ecaae789ec52c8169cd3e16a0848cb2d660ff6d9a',
    PROTOCOL: 'fda7f096947101f19ac2ffe424c49f49d7864bcf8abcfa6b9039ed2e1928fc6a',
    MOVES: '9b3ac8a877ff4e55a207240f55246439001bd4764a945f91b2385c0433715142',
    SOURCES: 'e16005ed0c51b04b9b1f77a75e94a1f962ddde8eb98fdf2d9ab7a37c8b0f1bb5',
}
FAST_DAY = date(2019, 6, 3)
FAST_ID = 'CUSIP.311900104'
FAST_KEY = (FAST_DAY, FAST_ID)
FAST_PRICE = Decimal('30.86')
SUCCESSION_DATES = (date(2019, 10, 1), date(2019, 11, 1), date(2019, 12, 2))


def source_witnesses(receipts, finra_path=None, cross_archive=None):
    finra = receipts['finra']
    excerpt = (finra['header'] + '\n' + finra['row'] + '\n').encode('ascii')
    volume, facility = volume_rows(excerpt, FAST_DAY, {'FAST'})['FAST']
    if volume <= 0:
        raise ValueError('Ожидалась положительная запись торговых отчетов FINRA')
    if finra_path is not None:
        raw = finra_path.read_bytes()
        lines = raw.decode('utf-8-sig').splitlines()
        if ((len(raw), sha256(raw).hexdigest()) != (finra['bytes'], finra['sha256'])
                or lines[0] != finra['header'] or lines[finra['line'] - 1] != finra['row']
                or int(lines[-1]) != len(lines) - 2
                or volume_rows(raw, FAST_DAY, {'FAST'}) != {'FAST': (volume, facility)}):
            raise ValueError('Полная сводка FINRA расходится с выдержкой')

    cross = receipts['crossstats']
    if cross['date'] != FAST_DAY.isoformat() or cross['listing'] != 'Q' or cross['closing_shares'] <= 0:
        raise ValueError('Не совпала запись аукциона Nasdaq')
    if cross_archive is not None:
        with ZipFile(cross_archive) as archive:
            if archive.namelist().count(cross['file']) != 1:
                raise ValueError('Ожидался один файл CrossStats на дату')
            raw = archive.read(cross['file'])
        if (len(raw), sha256(raw).hexdigest()) != (cross['bytes'], cross['sha256']):
            raise ValueError('Размер или хеш исходного CrossStats расходится')
        rows = list(csv.reader(raw.decode('ascii').splitlines()))
        matches = [(n, tuple(field.strip() for field in row)) for n, row in enumerate(rows, 1)
                   if len(row) > 1 and row[1].strip() == 'FAST']
        expected = (FAST_DAY.strftime('%m/%d/%Y'), 'FAST', cross['listing'],
                    str(cross['opening_shares']), str(cross['closing_shares']), str(cross['intraday_shares']), '')
        if matches != [(cross['line'], expected)]:
            raise ValueError('Полная сводка Nasdaq расходится с выдержкой')

    history = receipts['nasdaq_history']
    archive = receipts['archived_nasdaq']
    yahoo = receipts['archived_yahoo']
    nominal = Decimal(history['close_usd_adjusted']) * 2
    shares, remainder = divmod(history['daily_volume_adjusted'], 2)
    if (nominal != FAST_PRICE or nominal != Decimal(archive['close_usd_nominal']) or remainder
            or shares != archive['daily_volume_nominal'] or shares != yahoo['daily_volume_before_2025_split']
            or Decimal(yahoo['close_usd_before_2025_split']).quantize(Decimal('0.01')) != nominal):
        raise ValueError('Не совпали номинальная шкала и отдельный контроль исторического объема')
    return {
        'finra_reported_regular_session_shares': volume,
        'finra_facilities': facility,
        'nasdaq_closing_cross_shares': cross['closing_shares'],
        'nasdaq_daily_history_shares_in_2019_units': shares,
        's04_nominal_close_usd': str(nominal),
        'fast_target_cusip': FAST_ID,
        'used_for_overlay': 'finra_positive_reported_regular_session_volume',
    }


def profile(tape, day, candidates, trade):
    marks, events, _, _, _, _, halts, *_ = tape
    result = readiness.execution_checks(marks, events, day, sorted(candidates), trade, halts, None)
    missing = {}
    for reason, keys in result['gaps'].items():
        for key in keys:
            missing.setdefault(key, []).append(reason)
    if len(candidates) - len(missing) != result['all_conditions']:
        raise ValueError(f'Числитель и точные ключи разошлись на {day}')
    return result, missing


def compare_exits(tape, base_report, schedule, baseline, bridge):
    trade = tape[7]
    if FAST_KEY in trade:
        raise ValueError('FAST уже есть в исходном торговом наборе')
    overlay = trade | {FAST_KEY}
    past = {label: set() for label in readiness.SUPPORTS}
    totals = {label: {name: {'candidates': 0, 'admitted': 0}
                      for name in ('original', 'canonical', 'canonical_plus_fast')} for label in past}
    dates, removed, remaining = [], [], []
    changed = set()
    for (signal, reports), (day, rosters) in zip(base_report.items(), schedule, strict=True):
        if day.isoformat() != baseline['signals'][signal]['execution']:
            raise ValueError(f'Расписание исполнения расходится на {signal}')
        date_result = {'signal_date': signal, 'execution_date': day.isoformat(), 'supports': {}}
        for label, items in rosters.items():
            current = set(items)
            original_keys = past[label] - current
            old = bridge.day_sets({day: past[label]})[day]
            new = bridge.day_sets({day: current})[day]
            canonical_keys = old - new
            if label == 'basket' and canonical_keys != original_keys:
                raise ValueError(f'Канонизация изменила контрольную корзину на {day}')
            for prior_id in sorted(original_keys - canonical_keys):
                live = bridge.issue(day, prior_id)
                if live == prior_id or live not in current or (day, live) not in trade:
                    raise ValueError(f'Выбывшая пара {day}/{prior_id} не доказана как дубль')
                removed.append({'date': day.isoformat(), 'former_cusip': prior_id, 'active_cusip': live})
            if canonical_keys - original_keys:
                raise ValueError(f'Появилась новая возможность продажи на {day}')

            original, _ = profile(tape, day, original_keys, trade)
            if original != reports[label]['potential_off_roster_sales']:
                raise ValueError(f'Исходная проверка не повторилась на {day}/{label}')
            canonical, missing = profile(tape, day, canonical_keys, trade)
            supplemented, after = profile(tape, day, canonical_keys, overlay)
            if any(after.get(key, []) != causes for key, causes in missing.items() if (day, key) != FAST_KEY):
                raise ValueError(f'Изменились условия вне дополнения на {day}/{label}')
            changed.update((day, key, label) for key in missing.keys() ^ after.keys())
            if day == FAST_DAY and label == 'wide' and missing.get(FAST_ID) != ['independent_positive_session_volume']:
                raise ValueError('Для FAST должен отсутствовать только подтвержденный объем')
            if label == 'wide':
                remaining.extend({'date': day.isoformat(), 'security_id': key, 'gaps': after[key]}
                                 for key in sorted(after))
            results = {'original': original, 'canonical': canonical, 'canonical_plus_fast': supplemented}
            date_result['supports'][label] = {
                name: {'candidates': report['keys'], 'admitted': report['all_conditions']}
                for name, report in results.items()
            }
            for name, row in date_result['supports'][label].items():
                for field, count in row.items():
                    totals[label][name][field] += count
            past[label].update(current)
        dates.append(date_result)

    expected_removed = {(day.isoformat(), move.old_id, move.new_id)
                        for day in SUCCESSION_DATES for move in bridge.moves}
    observed_removed = {(row['date'], row['former_cusip'], row['active_cusip']) for row in removed}
    expected_wide = {'original': {'candidates': 90, 'admitted': 33},
                     'canonical': {'candidates': 84, 'admitted': 33},
                     'canonical_plus_fast': {'candidates': 84, 'admitted': 34}}
    if (observed_removed != expected_removed or len(removed) != 6 or totals['wide'] != expected_wide
            or len(remaining) != 50 or changed != {(FAST_DAY, FAST_ID, 'wide')}
            or (overlay - trade) != {FAST_KEY} or FAST_KEY in trade):
        raise ValueError('Не совпали точные множества ожидаемого покрытия')
    return {'counts': totals, 'by_session': dates, 'removed_duplicate_exits': removed,
            'remaining_wide_exits': remaining}


def calculate(finra_path=None, cross_archive=None):
    inputs = []
    for path, expected_sha in PINNED.items():
        info = file_info(path)
        if info['sha256'] != expected_sha:
            raise ValueError(f'Изменился зафиксированный вход {path.name}')
        inputs.append(info)
    receipts = source_witnesses(load_json(SOURCES), finra_path, cross_archive)
    rule = load_json(readiness.checks.RULE)
    tape, windows = readiness.source_tape(readiness.FIRST, readiness.LAST, rule)
    features, holders = readiness.checks.read_datapoints()
    report, schedule = readiness.schedule_report(tape, windows, rule, features, holders)
    baseline = load_json(BASELINE)
    if json.loads(json.dumps(report, default=str)) != baseline['signals']:
        raise ValueError('Не повторились принятые исходные флаги и составы')
    quotes = tape[0]
    row = quotes.loc[(pd.Timestamp(FAST_DAY), FAST_ID), :]
    if (Decimal(str(row[readiness.checks.MARK])) != FAST_PRICE
            or row['quote_status'] != 'conditional_nominal_vendor_close'
            or Decimal(str(row['share_factor_from_anchor'])) != 2):
        raise ValueError('Не совпала штатная цена FAST в единицах после сплита 2019')
    findings = compare_exits(tape, report, schedule, baseline, successor.IdentityBridge.read(MOVES))
    return {'inputs': [*inputs, file_info(Path(__file__))], 'fast': receipts, **findings,
            'scope': 'conditional_session_coverage_overlay_no_observed_order_fill'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--finra', type=Path, help='полный исходный CNMSshvol20190603.txt')
    parser.add_argument('--crossstats-zip', type=Path, help='архив с полным CrossStats20190603.txt')
    args = parser.parse_args()
    result = calculate(args.finra, args.crossstats_zip)
    receipt = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.check:
        if receipt != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Квитанция проверки продаж расходится\n')
        print('Повторились 33/90, 33/84 и 34/84, закрыт только ключ FAST')
    else:
        print(receipt, end='')


if __name__ == '__main__':
    main()
