"""Join the frozen USD Brookfield Property Partners quotes for the wide control."""

from argparse import ArgumentParser
import hashlib
from pathlib import Path
import re

import exchange_calendars as xcals
import numpy as np
import pandas as pd


EARLY_URL = ('https://www.kaggle.com/api/v1/datasets/download/jacksoncrow/'
             'stock-market-dataset?filename=stocks/BPY.csv')
EARLY_HASH = 'c3116f5b83cf336d7c808e68882a2423a82c92b46b73ade0d8b2630c8787e552'
LATE_URL = 'https://chartexchange.com/symbol/nasdaq-bpy/historical/'
LATE_HASH = 'a39f68e66519a5428476e2493a1d8045e210919a38d46e96e6d3cdc45e793a74'
FIRST = '2018-08-28'
BRIDGE_DATE = '2020-04-01'
LAST = '2021-07-26'
CASH_PER_UNIT = 0.3325
AFTER_BRIDGE_EX_DATES = ('2020-05-28', '2020-08-28', '2020-11-27', '2021-02-25')


def read_marks(early_path, late_path):
    assert hashlib.sha256(early_path.read_bytes()).hexdigest() == EARLY_HASH
    late_bytes = late_path.read_bytes()
    assert hashlib.sha256(late_bytes).hexdigest() == LATE_HASH
    early = pd.read_csv(early_path, parse_dates=['Date'], index_col='Date').sort_index()
    row_pattern = r'<tr id="\d{4}-\d{2}-\d{2}"><td>([^<]+)</td>(?:<td>[^<]+</td>){3}<td>([^<]+)</td>'
    rows = re.findall(row_pattern, late_bytes.decode())
    assert len(rows) == 370
    late = pd.Series({pd.Timestamp(day): float(close) for day, close in rows}, name='close').sort_index()
    overlap = early.Close.to_frame().join(late, how='inner')
    assert len(overlap) == 39
    np.testing.assert_allclose(overlap.Close, overlap.close, rtol=0, atol=0.000001)
    assert early.Close.loc[FIRST].round(2) == 20.87
    assert late.at[pd.Timestamp(LAST)] == 18.59
    early_proxy = early['Adj Close'].loc[FIRST:BRIDGE_DATE]
    payouts = pd.Series(0.0, index=late.index)
    payouts.loc[list(AFTER_BRIDGE_EX_DATES)] = CASH_PER_UNIT
    returns = (late + payouts) / late.shift()
    late_proxy = early_proxy.iloc[-1] * returns.loc[returns.index > BRIDGE_DATE].cumprod()
    marks = pd.concat([early_proxy, late_proxy]).rename('adjusted_proxy').to_frame()
    marks.index.name = 'date'
    calendar = xcals.get_calendar('XNYS')
    assert marks.index.equals(calendar.sessions_in_range(FIRST, LAST).tz_localize(None))
    assert marks.adjusted_proxy.gt(0).all()
    is_early = marks.index <= pd.Timestamp(BRIDGE_DATE)
    marks['ticker'] = 'BPY-DIRECT'
    marks['source_url'] = np.where(is_early, EARLY_URL, LATE_URL)
    marks['raw_sha256'] = np.where(is_early, EARLY_HASH, LATE_HASH)
    marks['evidence'] = np.where(is_early, 'Archived USD Yahoo adjusted closes for Nasdaq BPY.',
                                 'Nasdaq BPY market closes with four USD 0.3325 distributions '
                                 'through February 2021; issuer stopped common payouts after March.')
    marks['trade_allowed'] = True
    order = ['ticker', 'adjusted_proxy', 'source_url', 'raw_sha256', 'evidence', 'trade_allowed']
    return marks[order].reset_index()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('yahoo_snapshot', type=Path)
    parser.add_argument('chartexchange_snapshot', type=Path)
    parser.add_argument('output_csv', type=Path)
    args = parser.parse_args()
    read_marks(args.yahoo_snapshot, args.chartexchange_snapshot).to_csv(
        args.output_csv, index=False, date_format='%Y-%m-%d', float_format='%.10f', lineterminator='\n')


if __name__ == '__main__':
    main()
