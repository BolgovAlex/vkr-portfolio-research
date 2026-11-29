"""Measure the calendar coverage of Daily TAQ for the remaining early S02 windows."""

from argparse import ArgumentParser
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re

import exchange_calendars as xcals
import pandas as pd


HERE = Path(__file__).resolve().parent
INPUT = HERE / 'diagnostic_253_monthly.csv'
INDEX = HERE / 'nyse_taq_index.html'
RESULT = HERE / 'nyse_taq_boundary.json'
CATALOG = 'https://www.nyse.com/data-products/catalog/daily-taq/'
SAMPLES = 'https://ftp.nyse.com/Historical%20Data%20Samples/DAILY%20TAQ/'
PRICING = 'https://www.nyse.com/publicdocs/nyse/data/NYSE_Historical_Market_Data_Pricing.pdf#page=2'
FIRST = '1993-01-01'
WARMUP = 253


def audit():
    signals = pd.read_csv(INPUT, parse_dates=['date'])
    selected = signals.loc[signals.date.between('1993-06-30', '1996-02-29')]
    assert len(selected) == 33 and selected.shortfall_200.gt(0).all()
    calendar = xcals.get_calendar('XNYS', start='1988-12-01', end='2000-01-31')
    sessions = calendar.sessions_in_range(FIRST, selected.date.max()).tz_localize(None)
    windows = []
    for row in selected.itertuples(index=False):
        sessions_available = int(sessions.searchsorted(row.date, side='right'))
        windows.append({'signal': row.date.date().isoformat(), 'sessions_since_taq_start': sessions_available,
                        'calendar_has_full_warmup': sessions_available >= WARMUP,
                        'shortfall_to_200': int(row.shortfall_200)})
    too_short = [row for row in windows if not row['calendar_has_full_warmup']]
    sample_names = sorted(set(re.findall(r'href="(EQY_US_ALL_TRADE_(\d{8})\.gz)"', INDEX.read_text(), re.IGNORECASE)))
    assert sample_names
    observed = {datetime.strptime(day, '%Y%m%d').date().isoformat(): name for name, day in sample_names}
    return {
        'source_sha256': {path.name: sha256(path.read_bytes()).hexdigest() for path in (INPUT, INDEX)},
        'nyse_sources': {'catalog': CATALOG, 'sample_directory': SAMPLES, 'pricing': PRICING},
        'calendar_version': xcals.__version__,
        'first_licensed_history_date': FIRST,
        'earliest_253rd_session': sessions[WARMUP - 1].date().isoformat(),
        'selected_signal_count': len(windows),
        'windows_without_253_sessions_from_taq_start': len(too_short),
        'windows_with_253_calendar_sessions_from_taq_start': len(windows) - len(too_short),
        'shortfall_on_calendar_ineligible_signals': sum(row['shortfall_to_200'] for row in too_short),
        'shortfall_on_calendar_eligible_signals': sum(row['shortfall_to_200'] for row in windows if row['calendar_has_full_warmup']),
        'public_trade_samples': observed,
        'public_sample_dates_inside_target_period': [day for day in observed if FIRST <= day <= windows[-1]['signal']],
        'windows': windows,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(), indent=2) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
