"""Build and check an explicitly provisional historical US equity clearing calendar."""

from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
import csv
import hashlib
import json
from pathlib import Path

from integration import corporate_events_i1 as B
from tools.s04_next.calendar import CalendarNextOpen, calendar_releases, observed_bank_holidays
from tools.stage_close.s04_check import calendar as read_sessions, moment_price
from tools.stage_close.s04_settlement import T_PLUS_TWO_START


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/stages/s04/next'
SOURCES = OUT / 'primary_sources.json'
CASES = OUT / 'settlement_cases.csv'
FROZEN_MARKET = ROOT / 'data/release_v1/market_inputs/sessions.csv'
EXTENSION_MARKET = ROOT / 'data/long_history/market/sessions.csv'
SIGNALS = ROOT / 'research/stage_close/s04_causal/coverage_by_signal.csv'
START = date(2010, 7, 1)
LAST_TRADE = date(2022, 1, 3)
LAST_DAY = date(2022, 1, 10)


def rows(path):
    with path.open(encoding='utf-8', newline='') as source:
        yield from csv.DictReader(source)


def write_rows(path, items):
    with path.open('w', encoding='utf-8', newline='') as target:
        writer = csv.DictWriter(target, fieldnames=tuple(items[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(items)


def market_inputs():
    sessions = tuple(session for session in read_sessions(FROZEN_MARKET) if session.day >= START)
    tail = []
    for row in rows(EXTENSION_MARKET):
        day = date.fromisoformat(row['date'])
        if day > LAST_DAY:
            break
        if day > sessions[-1].day:
            tail.append(day)
    return sessions, tuple(session.day for session in sessions) + tuple(tail)


def dated_calendar(market_days, registry):
    bank_holidays = {day: name for year in range(START.year, LAST_DAY.year + 1)
                     for day, name in observed_bank_holidays(year) if START <= day <= LAST_DAY}
    evidence = {name: {date.fromisoformat(day): ids for day, ids in registry[name].items()}
                for name in ('bank_holiday_evidence', 'extra_clearing_days',
                             'confirm_market_and_settlement', 'confirm_neither_for_standard_equities')}
    assert set(evidence['bank_holiday_evidence']) <= bank_holidays.keys()
    assert all(key in registry['sources'] for group in evidence.values() for ids in group.values() for key in ids)
    market = set(market_days)
    clear = (market - bank_holidays.keys()) | evidence['extra_clearing_days'].keys()
    assert bank_holidays.keys() <= market
    assert evidence['extra_clearing_days'].keys().isdisjoint(market)
    assert evidence['confirm_market_and_settlement'].keys() <= (market & clear)
    assert evidence['confirm_neither_for_standard_equities'].keys().isdisjoint(market | clear)
    daily = []
    for offset in range((LAST_DAY - START).days + 1):
        day = START + timedelta(days=offset)
        ids = [key for group in evidence.values() for key in group.get(day, ())]
        if ids:
            basis = 'dated_primary_notice'
        elif day in bank_holidays:
            basis = 'inferred_bank_holiday_convention'
            ids = ['fed_banks', 'dtc_2017', 'dtc_2018']
        else:
            basis = 'xnys_calendar_default'
        daily.append({'date': day, 'xnys_trading_session': int(day in market),
                      'candidate_standard_equity_settlement_day': int(day in clear),
                      'bank_holiday': bank_holidays.get(day, ''), 'basis': basis,
                      'source_ids': '|'.join(ids)})
    return daily, tuple(sorted(clear))


def verify_published_cases(releases, market_only, registry):
    checked = []
    for row in rows(CASES):
        day = date.fromisoformat(row['trade_date'])
        expected = date.fromisoformat(row['settlement_date'])
        actual = releases[day].settlement_date
        assert actual == expected, (day, actual, expected)
        assert row['source_id'] in registry['sources']
        checked.append({**row, 'xnys_only_settlement_date': market_only[day].settlement_date.isoformat(),
                        'xnys_only_matches_source': market_only[day].settlement_date == expected})
    assert len({row['trade_date'] for row in checked}) == len(checked)
    return checked


def verify_release_full(releases, daily_calendar):
    by_day = {row['date']: row for row in daily_calendar}
    for trade, release in releases.items():
        remaining = 3 if trade < T_PLUS_TWO_START else 2
        day = trade
        market_distance = 0
        while remaining:
            day += timedelta(days=1)
            row = by_day[day]
            remaining -= row['candidate_standard_equity_settlement_day']
            market_distance += row['xnys_trading_session']
        assert release.settlement_date == day
        while True:
            day += timedelta(days=1)
            if by_day[day]['xnys_trading_session']:
                break
        assert (release.first_open_with_proceeds, release.session_distance) == (day, market_distance + 1)


def ledger_case(sessions, market_days, releases, sale_date, blocked_open, first_available_open):
    days = tuple(session for session in sessions if sale_date - timedelta(days=4) <= session.day <= first_available_open)
    assert days[0].day < sale_date and blocked_open in tuple(s.day for s in days)
    assert releases[sale_date].first_open_with_proceeds == first_available_open
    core = B.Ledger([B.Instrument('A', 'A'), B.Instrument('B', 'B')], cash='100', positions={'A': '1'})
    engine = CalendarNextOpen(core, days, market_days=market_days, releases=releases,
                              active_fraction='0.70', cost_bps='100')
    snapshots = {}
    for i, session in enumerate(days):
        day = session.day
        opens = {key: moment_price('100', day, B.Phase.OPEN, executable=True) for key in ('A', 'B')}
        closes = {key: moment_price('100', day, B.Phase.CLOSE) for key in ('A', 'B')}
        view = engine.run(day=day, opens=opens, closes=closes,
                          status={'A': 'quoted_regular_way', 'B': 'quoted_regular_way'})
        snapshots[day] = view
        if i + 1 < len(days):
            upcoming = days[i + 1].day
            if upcoming == sale_date:
                order = [('A', D('-1'), 'fixed_cash_reconciliation')]
            elif upcoming in {blocked_open, first_available_open}:
                order = [('B', D('1'), 'fixed_cash_reconciliation')]
            else:
                continue
            engine.submit(lambda *_: order, eligible={'A', 'B'})
    for day, snapshot in snapshots.items():
        expected = (D(200), D(70), D(0), {'A': D(1)})
        if sale_date <= day < first_available_open:
            expected = (D(199), D(70), D(99), {})
        if day == first_available_open:
            expected = (D(198), D(68), D(0), {'B': D(1)})
        actual = tuple(snapshot[key] for key in ('nav', 'active_cash', 'occupied_sale_proceeds', 'positions'))
        assert actual == expected, (day, actual, expected)
        assert snapshot['reserve'] == D(30)
    denied = [row for row in engine.trace if row['kind'] == 'order_refused']
    assert [(row['day'], row['reason']) for row in denied] == [(blocked_open, 'insufficient_available_cash')]
    fills = [row for row in engine.trace if row['kind'] == 'fill']
    assert [(row['day'], row['quantity'], row['fee']) for row in fills] == [
        (sale_date, D('-1'), D(1)), (first_available_open, D(1), D(1))]
    assert fills[0]['settlement_date'] == releases[sale_date].settlement_date
    released = [row for row in engine.trace if row['kind'] == 'sale_cash_available_at_open']
    assert [(row['day'], row['net_proceeds']) for row in released] == [(first_available_open, D(99))]
    return {'sale': str(sale_date), 'checked_sessions': len(snapshots),
            'independent_state_field_checks': len(snapshots) * 5,
            'blocked_open': str(blocked_open), 'settlement': str(fills[0]['settlement_date']),
            'first_open_with_proceeds': str(first_available_open),
            'journal': [row for row in engine.trace if row['kind'] in {
                'order_submitted', 'fill', 'order_refused', 'sale_cash_available_at_open', 'closing_audit'}]}


def main():
    started = datetime.now(timezone.utc).isoformat()
    registry = json.loads(SOURCES.read_text(encoding='utf-8'))
    sessions, market_days = market_inputs()
    calendar, clearing_days = dated_calendar(market_days, registry)
    actual = calendar_releases(market_days, clearing_days, LAST_TRADE)
    naive = calendar_releases(market_days, market_days, LAST_TRADE)
    verify_release_full(actual, calendar)
    cases = verify_published_cases(actual, naive, registry)
    controls = [ledger_case(sessions, market_days, actual, *map(date.fromisoformat, dates)) for dates in (
        ('2018-12-03', '2018-12-04', '2018-12-06'),
        ('2021-10-07', '2021-10-12', '2021-10-13'),
    )]
    assert actual[date(2017, 9, 1)].settlement_date == date(2017, 9, 7)
    assert actual[date(2017, 9, 5)].settlement_date == date(2017, 9, 7)
    assert actual[date(2022, 1, 3)].settlement_date == date(2022, 1, 5)
    differences = [row for row in calendar if row['xnys_trading_session'] !=
                   row['candidate_standard_equity_settlement_day']]
    daily_trades = []
    for day, timing in actual.items():
        original = naive[day]
        calendar_factors = [row for row in differences
                            if day < row['date'] <= max(timing.settlement_date, original.settlement_date)]
        inferred_gates = [row['date'] for row in calendar_factors if row['basis'] == 'inferred_bank_holiday_convention']
        daily_trades.append({'trade_date': day, 'standard_lag': 2 if day >= T_PLUS_TWO_START else 3,
            'candidate_settlement_date': timing.settlement_date,
            'candidate_first_open_with_proceeds': timing.first_open_with_proceeds,
            'xnys_only_settlement_date': original.settlement_date,
            'xnys_only_first_open_with_proceeds': original.first_open_with_proceeds,
            'candidate_minus_xnys_settlement_days': (timing.settlement_date - original.settlement_date).days,
            'candidate_minus_xnys_open_days': (timing.first_open_with_proceeds - original.first_open_with_proceeds).days,
            'calendar_difference_days': '|'.join(str(row['date']) for row in calendar_factors),
            'inferred_bank_holidays_in_window': '|'.join(map(str, inferred_gates))})
    session_after = dict(zip(market_days, market_days[1:]))
    by_trade = {row['trade_date']: row for row in daily_trades}
    signal_rows = [{**row, **by_trade[session_after[date.fromisoformat(row['signal_date'])]]} for row in rows(SIGNALS)]
    assert len(signal_rows) == 138 and sum(int(row['conditional_nominal_marks']) for row in signal_rows) == 31672

    output_rows = {'daily_calendar.csv': calendar, 'trade_dates.csv': daily_trades,
                   'month_end_application.csv': signal_rows, 'source_case_checks.csv': cases}
    for name, content in output_rows.items():
        write_rows(OUT / name, content)
    journal = OUT / 'ledger_checks.json'
    journal.write_text(json.dumps(controls, default=str, indent=2) + '\n', encoding='utf-8')
    inputs = [SOURCES, CASES, FROZEN_MARKET, EXTENSION_MARKET, SIGNALS, ROOT / 'research/contracts/experiment_template.json']
    code = [Path(__file__), ROOT / 'tools/s04_next/calendar.py', ROOT / 'tools/stage_close/s04_settlement.py',
            ROOT / 'tools/stage_close/s04_execution.py', ROOT / 'tools/stage_close/s04_check.py',
            ROOT / 'integration/corporate_events_i1.py']
    metrics = {
        'calendar_days': len(calendar), 'calculated_trade_dates': len(daily_trades),
        'dated_notice_days': sum(row['basis'] == 'dated_primary_notice' for row in calendar),
        'added_settlement_only_days': sum(not row['xnys_trading_session'] and
                                         row['candidate_standard_equity_settlement_day'] for row in calendar),
        'removed_clearing_on_market_days': dict(Counter(row['basis'] for row in calendar
            if row['xnys_trading_session'] and not row['candidate_standard_equity_settlement_day'])),
        'published_dates_matched': len(cases),
        'published_dates_missed_by_xnys_only': sum(not row['xnys_only_matches_source'] for row in cases),
        'daily_settlement_dates_changed': sum(bool(row['candidate_minus_xnys_settlement_days']) for row in daily_trades),
        'changed_daily_dates_with_inferred_holidays': sum(bool(row['candidate_minus_xnys_settlement_days']) and
            bool(row['inferred_bank_holidays_in_window']) for row in daily_trades),
        'daily_open_dates_changed': sum(bool(row['candidate_minus_xnys_open_days']) for row in daily_trades),
        'monthly_signal_days': len(signal_rows), 'monthly_conditional_nominal_marks': 31672,
        'monthly_settlement_dates_changed': sum(bool(row['candidate_minus_xnys_settlement_days']) for row in signal_rows),
        'monthly_open_dates_changed': sum(bool(row['candidate_minus_xnys_open_days']) for row in signal_rows),
        'monthly_nominal_rows_on_changed_dates': sum(int(row['conditional_nominal_marks']) for row in signal_rows
            if row['candidate_minus_xnys_open_days']),
        'ledger_independent_field_checks': sum(case['independent_state_field_checks'] for case in controls),
    }
    result = json.loads((ROOT / 'research/contracts/experiment_template.json').read_text(encoding='utf-8'))
    result.update(run_id='s04_20261118_dtc_settlement_v1', status='passed_calendar_research_checks',
                  question_id='S04.1/S04.3', reason_for_run='Separate trade, clearing and purchasing-power dates',
                  stage='development', protocol_id='s04_next_candidate_clearing_v1',
                  code_version_or_hash={p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in code},
                  input_hashes={p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs},
                  data_period=[str(START), str(LAST_DAY)],
                  configuration={'last_trade_date': str(LAST_TRADE), 'calendar': 'XNYS, dated notices and inferred holidays',
                                 'opening_cash_release': 'first XNYS open strictly after ordinary settlement date',
                                 'ledger_prices_and_orders': 'synthetic arithmetic fixtures on actual calendar dates'},
                  started_at=started, ended_at=datetime.now(timezone.utc).isoformat(), metrics=metrics,
                  outputs={name: hashlib.sha256((OUT / name).read_bytes()).hexdigest()
                           for name in [*output_rows, journal.name]},
                  review={'reviewer': None, 'checks': ['published settlement dates transcribed independently of code',
                          'independent day-by-day traversal of every calculated release',
                          'fixed Decimal ledger state and budget checks', '138 frozen monthly signal dates'],
                          'evidence': ['primary_sources.json', 'source_case_checks.csv', 'ledger_checks.json'],
                          'unresolved': ['full historical primary calendar', 'actual broker posting',
                                         'individual execution statuses and terminal outcomes']})
    (OUT / 'result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(metrics, indent=2))


if __name__ == '__main__':
    main()
