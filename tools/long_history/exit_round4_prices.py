"""Build the dated DVMT and 21st Century Fox stub marks used by the wide control."""

from argparse import ArgumentParser
import hashlib
from pathlib import Path
from zipfile import ZipFile

import exchange_calendars as xcals
import numpy as np
import pandas as pd


CRSP_HASH = '0aaf4f22aca6525ddf8500314b019dda65f4a21649a0b57b602dc244d2985ecc'
CRSP_URL = 'https://www.kaggle.com/datasets/meliodaz/crsp-with-mkt-ret-68-24'
JOHNBRICK_HASH = '42c80e69b854c85d7133d32d9cd43836a64aa8de7c8b4738d62986220527040f'
JOHNBRICK_URL = 'https://github.com/Johnbrick123/sp500-data'
DVMT_PERMNO = 16267
DVMT_FIRST = '2016-09-07'
DVMT_LAST = '2018-12-27'
FOX_STUB_DAY = '2019-03-19'


def file_hash(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def dvmt_marks(path):
    assert file_hash(path) == CRSP_HASH
    columns = ['PERMNO', 'date', 'SHRCD', 'EXCHCD', 'PRC', 'RET']
    with ZipFile(path) as archive, archive.open('crsp_data_dump_daily.csv') as source:
        blocks = pd.read_csv(source, usecols=columns, chunksize=750_000, dtype={'RET': str})
        quotes = pd.concat([block.loc[block.PERMNO.eq(DVMT_PERMNO)] for block in blocks])
    quotes['date'] = pd.to_datetime(quotes.date)
    quotes = quotes.loc[quotes.date.between(DVMT_FIRST, DVMT_LAST)].set_index('date').sort_index()
    assert quotes.index.is_unique and quotes.PRC.gt(0).all() and quotes.EXCHCD.eq(1).all()
    calendar = xcals.get_calendar('XNYS')
    sessions = calendar.sessions_in_range(DVMT_FIRST, DVMT_LAST).tz_localize(None)
    assert quotes.index.equals(sessions)
    assert quotes.PRC.iloc[0] == 48 and quotes.PRC.iloc[-1] == 80
    returns = pd.to_numeric(quotes.RET.iloc[1:])
    closing_returns = quotes.PRC.pct_change().iloc[1:]
    difference = (returns - closing_returns).abs()
    # Use the no-election closing price through the final December 21 election cutoff.
    assert difference.index[difference.gt(0.000001)].tolist() == [pd.Timestamp('2018-12-24')]
    np.testing.assert_allclose(quotes.PRC.loc['2018-12-21':'2018-12-24'], [102.73, 80.50])
    return pd.DataFrame({
        'date': quotes.index, 'ticker': 'DVMT-DIRECT', 'adjusted_proxy': quotes.PRC.to_numpy(),
        'source_url': CRSP_URL, 'raw_sha256': CRSP_HASH, 'trade_allowed': True,
        'evidence': f'NYSE nominal Close for Class V tracking common stock. CRSP PERMNO {DVMT_PERMNO}.',
    })


def fox_stub_marks(path):
    assert file_hash(path) == JOHNBRICK_HASH
    old_names = {'FOX-201903': 'TFCF', 'FOXA-201903': 'TFCFA'}
    quotes = pd.read_parquet(path, columns=['date', 'ticker', 'close', 'source'],
                             filters=[('ticker', 'in', list(old_names)),
                                      ('date', '==', pd.Timestamp(FOX_STUB_DAY))]).sort_values('ticker')
    assert list(quotes.close) == [49.61, 49.69] and quotes.source.eq('tiingo').all()
    symbols = quotes.ticker.map(old_names)
    return pd.DataFrame({
        'date': quotes.date, 'ticker': symbols + '-DIRECT', 'adjusted_proxy': quotes.close,
        'source_url': JOHNBRICK_URL, 'raw_sha256': JOHNBRICK_HASH, 'trade_allowed': False,
        'evidence': symbols.map(lambda symbol: f'One-day post-distribution stub under Nasdaq {symbol}. '
                                f'Nominal Close also listed at https://chartexchange.com/symbol/nasdaq-'
                                f'{symbol.lower()}/historical/. Nasdaq symbol reuse alert DTN2019-05.'),
    })


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('raw_archive', type=Path)
    parser.add_argument('johnbrick_prices', type=Path)
    parser.add_argument('output_csv', type=Path)
    args = parser.parse_args()
    prices = pd.concat([dvmt_marks(args.raw_archive), fox_stub_marks(args.johnbrick_prices)], ignore_index=True)
    assert not prices.duplicated(['date', 'ticker']).any()
    columns = ['date', 'ticker', 'adjusted_proxy', 'source_url', 'raw_sha256', 'evidence', 'trade_allowed']
    prices.to_csv(args.output_csv, columns=columns, index=False, date_format='%Y-%m-%d',
                  float_format='%.10f', lineterminator='\n')


if __name__ == '__main__':
    main()
