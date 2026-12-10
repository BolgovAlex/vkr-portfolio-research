"""Add missing conditional accounting input with visible source and use scope."""

import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd

from tools.s09.s04_economic_rights import MARK, SpinOff


TERMINAL_CASH = Path(__file__).resolve().with_name('terminal_cash.csv')
ROUND6 = TERMINAL_CASH.parents[2] / 'algorithm_growth/round6'
CSCO_PANEL = TERMINAL_CASH.parents[3] / 'data/release_v1/prices/daily_panel.parquet'
CSCO_KEY = 'CUSIP.17275R102'
CSCO_FIRST = date(2021, 9, 2)
CARRY_CASH = TERMINAL_CASH.with_name('carry_cash.csv')
DISTRIBUTION_CASH = ROUND6 / 'mrk_ibm_distributions/terms.csv'
DISTRIBUTION_MARKS = (
    ROUND6 / 'mrk_ibm_distributions/parent_valuation_marks.csv',
    ROUND6 / 'mrk_ibm_distributions/child_valuation_marks.csv',
    ROUND6 / 'ip_o_distributions/valuation_marks.csv',
)
SPIN_OFFS = {
    (date(2021, 6, 3), 'CUSIP.58933Y105'): SpinOff('CUSIP.68622V106', 1, 10),
    (date(2021, 11, 15), 'CUSIP.756109104'): SpinOff('CUSIP.68629Y103', 1, 10),
}


def confirm_terminal_cash(events, end):
    amended = {day: dict(rows) for day, rows in events.items()}
    receipts = []
    with TERMINAL_CASH.open(encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            announced, ex, record, pay = (date.fromisoformat(row[key]) for key in (
                'announced_date', 'ex_date', 'record_date', 'pay_date',
            ))
            key = row['security_id']
            old = amended[ex][key]
            rate = Decimal(row['amount_usd'])
            if not (announced < ex <= record < pay and ex <= end < pay and rate > 0):
                raise ValueError(f'Неверные условия выплаты {ex} {key}')
            if (not old.cash_failure or old.basis_failure or old.split_ratio != 1
                    or old.event_type != 'dividends' or old.source_symbol != row['ticker']
                    or not pd.isna(old.payable_on)):
                raise ValueError(f'Исходная запись о выплате изменилась {ex} {key}')
            if Decimal(str(old.cash_usd)) != rate:
                # For O the legacy tape has no value; the original issuer announcement supplies it.
                if not (row['ticker'] == 'O' and old.cash_usd == 0
                        and old.event_status == 'unresolved_cash_amount_or_payment'):
                    raise ValueError(f'Сумма эмитента отличается от выпуска {ex} {key}')
            amended[ex][key] = old._replace(cash_failure=False, cash_usd=float(rate),
                                           payable_on=pd.Timestamp(pay),
                                           event_evidence=row['issuer_url'],
                                           event_status='confirmed_post_terminal_payment',
                                           cash_source_grade='issuer_confirmed_amount_record_pay')
            receipts.append(row)
    return amended, receipts


def carry_prices(marks, clocks):
    points = {}
    first_day = {key: day for day, key in SPIN_OFFS}
    first_day.update({right.child: day for (day, _), right in SPIN_OFFS.items()})
    for path in DISTRIBUTION_MARKS:
        with path.open(encoding='utf-8', newline='') as stream:
            for row in csv.DictReader(stream):
                key = row['security_id']
                if key not in first_day:
                    continue
                day = date.fromisoformat(row['date'])
                value = Decimal(row['nominal_close_usd'])
                if ((day, key) in points or day not in clocks or day < first_day[key]
                        or not value.is_finite() or value <= 0 or row['scope'] != 'valuation_only'
                        or row['execution_allowed'] != 'False'):
                    raise ValueError(f'Некорректная цена выделения {day} {key}')
                points[day, key] = value
    expected = {(day, key) for key, start in first_day.items() for day in clocks if start <= day}
    if points.keys() != expected:
        raise ValueError('Неполная дневная лента выделения')
    points.update(csco_prices(marks, clocks))
    result = marks.copy()
    added = set()
    for (day, key), value in sorted(points.items()):
        loc = (pd.Timestamp(day), key)
        prior = result.at[loc, MARK] if loc in result.index else float('nan')
        if pd.notna(prior):
            if abs(Decimal(str(prior)) - value) > Decimal('0.01'):
                raise ValueError(f'Расхождение оценок выделения {day} {key}: {prior}, {value}')
            continue
        result.at[loc, MARK] = float(value)
        result.at[loc, 'quote_status'] = 'supplemental_nominal_valuation_only'
        added.add((day, key))
    return result.sort_index(), added


def csco_prices(marks, clocks):
    anchor = date(2021, 9, 1)
    names = ['date', 'close_nominal', 'source_split_normalization_factor', 'ohlc_quality_valid']
    panel = pd.read_parquet(CSCO_PANEL, columns=names, filters=[
        ('security_id', '=', 'US.CIK0000858877.COMMON'), ('source_symbol', '=', 'CSCO'),
        ('date', '>=', str(anchor)), ('date', '<=', str(max(clocks))),
    ]).set_index('date', verify_integrity=True)
    expected = {str(day) for day in clocks if day >= anchor}
    if (set(panel.index) != expected or not panel.ohlc_quality_valid.all()
            or not panel.source_split_normalization_factor.eq(1).all()):
        raise ValueError('Неполная или несовместимая лента CSCO')
    cent = Decimal('0.01')
    prices = {day: Decimal(str(value)) for day, value in panel.close_nominal.items()}
    if any(not value.is_finite() or value <= 0 for value in prices.values()):
        raise ValueError('Некорректная дневная оценка CSCO')
    anchor_price = (pd.Timestamp(anchor), CSCO_KEY)
    if prices[str(anchor)].quantize(cent) != Decimal(str(marks.at[anchor_price, MARK])):
        raise ValueError('Не сошлась общая номинальная цена CSCO на 01.09.2021')
    return {(day, CSCO_KEY): prices[str(day)].quantize(cent) for day in clocks if day >= CSCO_FIRST}


def confirm_carry_cash(events, marks, days, decisions):
    with CARRY_CASH.open(encoding='utf-8', newline='') as stream:
        receipts = list(csv.DictReader(stream))
    with DISTRIBUTION_CASH.open(encoding='utf-8', newline='') as stream:
        receipts.extend({'ex_date': row['date'], 'security_id': row['security_id'], 'ticker': row['symbol'],
                         'record_date': row['record_date'], 'pay_date': row['pay_date'],
                         'amount_usd': row['amount_usd'], 'issuer_url': row['source_url']}
                        for row in csv.DictReader(stream) if row['symbol'] in {'MRK', 'OGN'})
    template_date = date(2021, 6, 14)
    template = events[template_date]['CUSIP.58933Y105']
    release_ids = {'MRK': 'US.CIK0000310158.COMMON', 'CSCO': 'US.CIK0000858877.COMMON',
                   'OGN': 'US.CIK0001821825.COMMON'}
    for row in receipts:
        ex, record, pay = (date.fromisoformat(row[key]) for key in ('ex_date', 'record_date', 'pay_date'))
        key, rate = row['security_id'], Decimal(row['amount_usd'])
        if ex not in days or not ex <= record < pay or rate <= 0 or (pd.Timestamp(ex), key) not in marks.index:
            raise ValueError(f'Неверные условия для удержания {ex} {key}')
        current = events.get(ex, {}).get(key)
        if current is not None:
            if (current.cash_failure or current.basis_failure or current.split_ratio != 1
                    or Decimal(str(current.cash_usd)) != rate or current.payable_on.date() != pay):
                raise ValueError(f'Расхождение условий удержания {ex} {key}')
            continue
        signal = max(day for day in decisions if day < ex)
        events.setdefault(ex, {})[key] = template._replace(
            signal_date=pd.Timestamp(signal), date=pd.Timestamp(ex), security_id=key,
            v1_security_id=release_ids[row['ticker']], source_symbol=row['ticker'], event_type='dividends',
            event_status='confirmed_cash_on_carried_position', cash_usd=float(rate), payable_on=pd.Timestamp(pay),
            event_evidence=row['issuer_url'], cash_source_grade='issuer_or_official_case',
        )
    return receipts


def restore(tape, rights, *, end):
    marks, events, signals, clocks, releases, cta, halts, trades, instruments, files = tape
    events, cash = confirm_terminal_cash(events, end)
    marks, extra_marks = carry_prices(marks, clocks)
    carry_cash = confirm_carry_cash(events, marks, clocks, signals)
    if set(rights.spin_offs) & SPIN_OFFS.keys():
        raise ValueError('Повтор уже зарегистрированного распределения')
    for (day, key), _ in SPIN_OFFS.items():
        original = events[day].pop(key)
        if (original.cash_failure or not original.basis_failure or original.event_type != 'splits'
                or original.event_status != 'unresolved_basis_distribution_or_multiple_actions'):
            raise ValueError(f'Исходная запись о распределении изменилась {day} {key}')
    amended_rights = type(rights)(rights.spin_offs | SPIN_OFFS,
                                  rights.valuation_only | extra_marks, rights.split_fractions)
    raw = (marks, events, signals, clocks, releases, cta, halts, trades, instruments,
           [*files, TERMINAL_CASH, CARRY_CASH, DISTRIBUTION_CASH, *DISTRIBUTION_MARKS])
    return amended_rights.prepare(raw), amended_rights, {
        'terminal_cash': cash,
        'carry_cash': carry_cash,
        'spin_offs': [{'date': day, 'parent': key, 'child': right.child, 'child_per_parent': '1/10'}
                      for (day, key), right in SPIN_OFFS.items()],
        'added_valuation_only': len(extra_marks),
    }
