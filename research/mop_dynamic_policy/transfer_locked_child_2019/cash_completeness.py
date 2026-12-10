"""Verify additional ordinary dividends without changing the first-pass event tape."""

import argparse
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from research.mop_dynamic_policy.transfer_locked_child_2019 import run
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
SOURCES = HERE / 'cash_sources.json'
PROTOCOL = HERE / 'CASH_COMPLETENESS_PROTOCOL.md'
ORIGINAL_DAILY_SHA256 = '191af137d5c8a69ebd4c2cfa27a0c8046a0d95cabd4032ac4d0985107a4169d5'
HISTORICAL_RESULT_SHA256 = '73d4081c18691b69aae5f4b275b8e221fb46c8d8066be48245e30a6ef8e18f4e'
BASE_RESULT = HERE / 'result.json'
PINS = {
    SOURCES: '9736fb4b40e52d02444b3ae4806b5021ee29df0531fa35248b6eacbf1427bf56',
    PROTOCOL: '151311f867ca4f4828e1ca294b743b4ecdad90ee4c55790af2c9933348cf7a5b',
}
MUTABLE = ('cash_usd', 'open_dividend_receivables_usd', 'paid_today_usd', 'known_subtotal_usd',
           'strict_nav_usd', 'nav_with_fraction_mark_proxy_usd')
STABLE = tuple(column for column in run.DAILY_FIELDS if column not in MUTABLE)
DELTA_FIELDS = tuple('delta_' + column for column in MUTABLE)
PARENTS = {'FMC': 'CUSIP.302491303', 'VFC': 'CUSIP.918204108'}


def verify_dates(data, dates, baseline):
    existing = {(term['security_id'], term['ex']) for book in baseline['books'].values()
                for term in book['cash_events']}
    additions, verified = [], []
    for row in data['additional_dividends']:
        published, ex, record, pay = (date.fromisoformat(row[name]) for name in ('source_published', 'ex', 'record', 'pay'))
        key = row['security_id'], ex
        if row['security_id'] != PARENTS[row['symbol']] or key in existing:
            raise ValueError(f'Неверный выпуск или повтор денежного события {key}')
        if (not published < ex < record < pay or record not in dates or dates.index(record) < 2
                or dates[dates.index(record) - 1] != ex or ex.year != 2019):
            raise ValueError(f'Условия T+2 не подтверждены {key}')
        if not row['source'].startswith('https://') or (pay <= run.END and pay not in dates):
            raise ValueError(f'Источник или объявленная дата выплаты расходятся {key}')
        item = run.CashTerm(row['security_id'], ex, pay, run.price(row['usd']), row['source'])
        additions.append(item)
        existing.add(key)
        verified.append({
            **row, 'last_cum_session': dates[dates.index(record) - 2].isoformat(),
            'pay_within_book': pay <= run.END,
        })
    if len(additions) != 5:
        raise ValueError('Ожидалось пять подтвержденных новых ключей')
    outside = data['opening_entitlement_outside_scope']
    ex, record, pay = (date.fromisoformat(outside[k]) for k in ('ex', 'record', 'pay'))
    if not ex < record < run.START < pay <= run.END or (outside['security_id'], ex) in existing:
        raise ValueError('Начальное денежное право не должно возникать из конечной позиции')
    return additions, verified


def confirm_ordinary_dividends(expected, original, supplemented):
    def events(report):
        return [term for book in report['books'].values() for term in book['cash_events']]

    old, new = events(original), events(supplemented)
    coverage = {}
    for symbol, proof in expected.items():
        target = proof['security_id']
        old_rows = [item for item in old if item['security_id'] == target]
        observed = [item for item in new if item['security_id'] == target]
        if (sorted(item['ex'].isoformat() for item in observed) != proof['ex_dates']
                or sum(item['rate_usd'] for item in observed) != Decimal(proof['usd_per_share'])):
            raise ValueError(f'Объявленные родительские или дочерние дивиденды не совпали {symbol}')
        coverage[symbol] = {
            'previous_count': len(old_rows),
            'new_count': len(observed),
            'published_count': len(proof['ex_dates']),
            'new_annual_rate_usd': str(sum(item['rate_usd'] for item in observed)),
            'source': proof['source'],
        }
    return coverage


def expected_change(parent, day, additions):
    changed = [item for item in additions if item.instrument == parent]
    cash = run.SHARES * sum((item.rate for item in changed if item.pay <= day), Decimal(0))
    pending = run.SHARES * sum((item.rate for item in changed if item.ex <= day < item.pay), Decimal(0))
    pay_today = run.SHARES * sum((item.rate for item in changed if item.pay == day), Decimal(0))
    return cash, pending, pay_today


def compare_rows(before, after, additions):
    result = []
    for base, new in zip(before, after, strict=True):
        if (any(base[key] != new[key] for key in STABLE)
                or (base['strict_nav_usd'] is None) != (new['strict_nav_usd'] is None)):
            raise ValueError(f'Неустойчивая рыночная или правовая часть {new["parent"]} {new["date"]}')
        delta = tuple(new[key] - base[key] if new[key] is not None else None for key in MUTABLE)
        cash, claim, paid_today = expected_change(new['parent'], date.fromisoformat(new['date']), additions)
        total_delta = cash + claim
        expected = (cash, claim, paid_today, total_delta,
                    total_delta if base['strict_nav_usd'] is not None else None, total_delta)
        if delta != expected:
            raise ValueError(f'Разошлись парные денежные дельты {new["parent"]} {new["date"]}')
        result.append({**new, **dict(zip(DELTA_FIELDS, delta, strict=True))})
    return result


def calculate():
    inputs = [run.residual.previous.lock(path, expected) for path, expected in PINS.items()]
    prior, before = run.calculate()
    if json.loads(json.dumps(prior, default=str)) != load_json(BASE_RESULT):
        raise ValueError('Свежий исходный расчет расходится с действующей контрольной квитанцией')
    if sha256(run.render_daily(before).encode()).hexdigest() != ORIGINAL_DAILY_SHA256:
        raise ValueError('Дневная лента расходится с контрольной до проверки полноты дивидендов')
    data = load_json(SOURCES)
    dates = sorted({date.fromisoformat(row['date']) for row in before})
    additions, terms = verify_dates(data, dates, prior)
    current, after = run.calculate(supplemental_cash=additions)
    coverage = confirm_ordinary_dividends(data['published_ordinary_dividend_totals'], prior, current)
    rows = compare_rows(before, after, additions)
    changes = {}
    for name, case in current['books'].items():
        parent = case['terminal']['parent']
        supported = [row for row in rows if row['parent'] == parent]
        terminal = supported[-1]
        changes[name] = {
            'strict_nav_count_before_after': [prior['books'][name]['strict_complete'], case['strict_complete']],
            'conditional_count_before_after': [prior['books'][name]['conditional_price_complete'],
                                              case['conditional_price_complete']],
            'dates_with_known_nav_delta': sum(row['delta_known_subtotal_usd'] != 0 for row in supported),
            'terminal_before': prior['books'][name]['terminal'],
            'terminal_after': case['terminal'],
            'terminal_deltas': {key: terminal[key] for key in DELTA_FIELDS},
            'cash_events': case['cash_events'],
        }
    report = {
        'inputs': inputs + [file_info(path) for path in (Path(__file__), Path(run.__file__), HERE / 'daily.csv', BASE_RESULT)],
        'scope': 'ordinary_dividends_checked_against_issuer_2019_disclosures_in_no_trade_hold_books',
        'original_snapshot': {'daily_sha256': ORIGINAL_DAILY_SHA256,
                              'historical_first_run_result_sha256': HISTORICAL_RESULT_SHA256},
        'paired_daily_rows': len(rows),
        'issuer_cash_event_coverage': coverage,
        'issuer_totals_covered_before_after': [
            sum(item['previous_count'] for item in coverage.values()), sum(item['new_count'] for item in coverage.values())
        ],
        'issuer_totals_event_count': sum(item['published_count'] for item in coverage.values()),
        'opening_entitlement_excluded': data['opening_entitlement_outside_scope'],
        'verified_additions': terms,
        'books': changes,
    }
    return report, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args()
    report, rows = calculate()
    document = json.dumps(report, ensure_ascii=False, indent=2, default=str) + '\n'
    daily = run.render_daily(rows, run.DAILY_FIELDS + DELTA_FIELDS)
    for file, body in ((HERE / 'cash_result.json', document), (HERE / 'cash_daily.csv', daily)):
        if args.write:
            file.write_text(body, encoding='utf-8')
        elif file.read_text(encoding='utf-8') != body:
            parser.exit(1, f'Разошлись результаты полноты денежных событий {file.name}\n')
    print(f'Совпали {report["paired_daily_rows"]} парных дневных строк и пять дивидендных дополнений')


if __name__ == '__main__':
    main()
