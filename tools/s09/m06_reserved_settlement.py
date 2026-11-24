"""Build the reserved standard US-equity cash release calendar from date metadata."""

from argparse import ArgumentParser
from bisect import bisect_right
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from tools.s04_next.calendar import calendar_releases
from tools.stage_close.s03 import ROOT, file_info, load_json
from tools.stage_close.s04_settlement import T_PLUS_ONE_START


OUT = ROOT / 'research/completion/m06_settlement_extension'
SOURCES = OUT / 'sources.json'
MARKET = ROOT / 'data/long_history/market/sessions.csv'
M06 = ROOT / 'research/completion/m06_admission/by_month.csv'
QUOTES = ROOT / 'research/completion/m02_reserved_quotes'
DIVIDENDS = OUT / 'october_entry_dividends.csv'
START = date(2022, 1, 3)
END = date(2026, 1, 2)


def october_rights(releases):
    signal_date, ex_date = '2022-09-30', '2022-10-03'
    signals, execution = (QUOTES / f'{layer}_coverage.parquet' for layer in ('signal', 'execution'))
    selection = [('signal_date', '=', signal_date)]
    keys = pd.read_parquet(signals, columns=['security_id', 'ticker'], filters=selection)
    status = pd.read_parquet(execution, columns=['security_id', 'next_scheduled_session', 'next_cash_event',
        'next_basis_event', 'next_pending_spin_off', 'holder_provider_or_known_event_days'], filters=selection)
    status = status.merge(keys, on='security_id', validate='one_to_one')
    assert status.next_scheduled_session.eq(ex_date).all()
    assert not status[['next_basis_event', 'next_pending_spin_off']].any().any()
    events = pd.read_csv(DIVIDENDS, dtype='string')
    expected = status.loc[status.next_cash_event, ['ticker', 'security_id']]
    assert len(events.merge(expected, on=['ticker', 'security_id'], validate='one_to_one')) == len(events) == len(expected)
    assert events.ex_date.eq(ex_date).all() and events.announcement_date.le(signal_date).all()
    assert events.record_date.eq(str(releases[date.fromisoformat(signal_date)].settlement_date)).all()
    assert events.record_date.lt(str(releases[date.fromisoformat(ex_date)].settlement_date)).all()
    inputs = [signals, execution, DIVIDENDS]
    for term in events.itertuples(index=False):
        archive = ROOT / f'data/release_v1/prices/raw/future_{term.ticker}.json'
        chart, = json.loads(archive.read_bytes(), parse_float=Decimal)['chart']['result']
        meta = chart['meta']
        assert meta['symbol'] == term.ticker and meta['currency'] == 'USD'
        local = ZoneInfo(meta['exchangeTimezoneName'])
        event, = [entry for entry in chart['events']['dividends'].values()
                  if str(datetime.fromtimestamp(entry['date'], local).date()) == ex_date]
        assert event['amount'] == Decimal(term.cash_usd)
        inputs.append(archive)
    return {'signal_date': signal_date, 'scheduled_entry': ex_date, 's02_keys': len(status),
            'matched_ordinary_cash_events': len(events),
            'whole_month_keys_with_provider_or_known_event_flag': int(status.holder_provider_or_known_event_days.gt(0).sum()),
            'ex_day_purchase_settles_after_record_date': True}, inputs


def build():
    sources = load_json(SOURCES)
    market = pd.read_csv(MARKET, usecols=['date', 'open_at_utc', 'close_at_utc'], parse_dates=['date'])
    covered = market.loc[market.date.ge(pd.Timestamp(START))]
    observed = tuple(covered.date.dt.date)
    assert observed[-1] == date(2025, 12, 31)
    assert covered.loc[covered.date.eq('2025-11-28'), 'close_at_utc'].item() == '2025-11-28 18:00:00+00:00'
    tail = tuple(map(date.fromisoformat, sources['exchange_calendar_tail']['trading_sessions']))
    trading = (*observed, *tail)
    without_settlement = set(map(date.fromisoformat, sources['trading_without_standard_settlement']))
    without_trading = set(map(date.fromisoformat, sources['standard_settlement_without_trading']))
    assert without_settlement <= set(trading) and not without_trading.intersection(trading)
    clearing = tuple(sorted(set(trading).difference(without_settlement) | without_trading))
    assert set(clearing).difference(trading) == without_trading
    releases = calendar_releases(trading, clearing, END)
    naive = calendar_releases(trading, trading, END)
    for date_pair, (settlement, spendable) in {
        '2022-04-13': ('2022-04-18', '2022-04-19'),
        '2022-10-07': ('2022-10-12', '2022-10-13'),
        '2022-11-09': ('2022-11-14', '2022-11-15'),
        '2023-11-08': ('2023-11-10', '2023-11-13'),
        '2024-05-24': ('2024-05-29', '2024-05-30'),
        '2024-05-28': ('2024-05-29', '2024-05-30'),
        '2024-10-11': ('2024-10-15', '2024-10-16'),
        '2025-01-08': ('2025-01-09', '2025-01-10'),
        '2025-01-10': ('2025-01-13', '2025-01-14'),
        '2025-04-17': ('2025-04-21', '2025-04-22'),
        '2025-11-10': ('2025-11-12', '2025-11-13'),
        '2025-11-28': ('2025-12-01', '2025-12-02'),
        '2025-12-31': ('2026-01-02', '2026-01-05'),
        '2026-01-02': ('2026-01-05', '2026-01-06'),
    }.items():
        result = releases[date.fromisoformat(date_pair)]
        assert (str(result.settlement_date), str(result.first_open_with_proceeds)) == (settlement, spendable)

    rows = pd.DataFrame({
        'trade_date': day,
        'standard_lag': 1 if day >= T_PLUS_ONE_START else 2,
        'candidate_settlement_date': terms.settlement_date,
        'candidate_first_open_with_proceeds': terms.first_open_with_proceeds,
        'xnys_only_settlement_date': naive[day].settlement_date,
        'xnys_only_first_open_with_proceeds': naive[day].first_open_with_proceeds,
    } for day, terms in releases.items())
    signals = pd.read_csv(M06, usecols=['signal_date', 'next_scheduled_session'], dtype='string')
    assert len(signals) == 48 and pd.isna(signals.next_scheduled_session.iloc[-1])
    expected_sessions = [trading[bisect_right(trading, date.fromisoformat(day))] for day in signals.signal_date]
    assert list(map(str, expected_sessions[:-1])) == signals.next_scheduled_session.iloc[:-1].tolist()
    scheduled = pd.DataFrame({
        'signal_date': signals.signal_date,
        'trade_date': expected_sessions,
    }).merge(rows[['trade_date', 'standard_lag', 'candidate_settlement_date',
                    'candidate_first_open_with_proceeds']], on='trade_date', validate='one_to_one')
    tables = {'trade_dates.csv': rows, 'scheduled_months.csv': scheduled}
    payloads = {}
    for name, frame in tables.items():
        buffer = StringIO()
        frame.to_csv(buffer, index=False, lineterminator='\n')
        payloads[name] = buffer.getvalue().encode()
    sale_dates_moved = rows.candidate_settlement_date.ne(rows.xnys_only_settlement_date)
    opens_moved = rows.candidate_first_open_with_proceeds.ne(rows.xnys_only_first_open_with_proceeds)
    rights, rights_inputs = october_rights(releases)
    receipt = {
        'status': 'calendar_candidate_only_no_trade_or_portfolio_admission',
        'input_mode': 'exchange calendar, S02 issue keys and dated event metadata, no price or portfolio outcomes',
        'start_trade_date': str(START), 'end_trade_date': str(END),
        'trade_date_rows': len(rows), 'trade_date_rows_by_year': dict(sorted(Counter(str(day.year) for day in releases).items())),
        'frozen_signal_rows': len(scheduled),
        'published_next_session_agreements': len(scheduled) - 1,
        'settlement_dates_differ_from_trading_calendar': int(sale_dates_moved.sum()),
        'spendable_open_dates_differ_from_trading_calendar': int(opens_moved.sum()),
        'one_session_rights_pilot': rights,
        'strict_executable_cash_months_admitted': 0,
        'inputs': [file_info(path) for path in (MARKET, M06, SOURCES, Path(__file__),
                   ROOT / 'tools/s04_next/calendar.py', ROOT / 'tools/stage_close/s04_settlement.py', *rights_inputs)],
        'output_sha256': {name: sha256(data).hexdigest() for name, data in payloads.items()},
    }
    payloads['verification.json'] = (json.dumps(receipt, indent=2, allow_nan=False) + '\n').encode()
    return payloads


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    for name, payload in build().items():
        path = OUT / name
        if args.check:
            if path.read_bytes() != payload:
                raise SystemExit(f'Mismatch in {path.relative_to(ROOT)}')
        else:
            path.write_bytes(payload)


if __name__ == '__main__':
    main()
