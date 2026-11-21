"""Build normalized, dated successor marks for the wide historical control."""

from argparse import ArgumentParser
import hashlib
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd


PERMNO = 16851
SYMBOL = 'DWDP-DIRECT'
SOURCE_HASH = '0aaf4f22aca6525ddf8500314b019dda65f4a21649a0b57b602dc244d2985ecc'
SOURCE = 'https://www.kaggle.com/datasets/meliodaz/crsp-with-mkt-ret-68-24'


def extract(raw_archive):
    with raw_archive.open('rb') as raw:
        assert hashlib.file_digest(raw, 'sha256').hexdigest() == SOURCE_HASH
    columns = ['PERMNO', 'date', 'SHRCD', 'EXCHCD', 'PRC', 'RET']
    matches = []
    with ZipFile(raw_archive) as archive, archive.open('crsp_data_dump_daily.csv') as source:
        for block in pd.read_csv(source, usecols=columns, chunksize=750_000,
                                 dtype={'PERMNO': 'int64', 'RET': str}):
            select = block.loc[block.PERMNO.eq(PERMNO)]
            if not select.empty:
                matches.append(select)
    rows = pd.concat(matches, ignore_index=True)
    rows['date'] = pd.to_datetime(rows.date)
    assert not rows.duplicated(['PERMNO', 'date']).any()
    return rows


def proxy_prices(rows, source_prices, source_prices_hash):
    ordinary = rows.loc[rows.SHRCD.isin([10, 11, 12]) & rows.EXCHCD.eq(1) & rows.PRC.gt(0)].sort_values('date')
    returns = pd.to_numeric(ordinary.RET, errors='coerce')
    assert (returns.iloc[1:] > -1).all()
    assert ordinary.date.iat[0] == pd.Timestamp('2017-09-01')
    close = ordinary.PRC
    returns.iloc[0] = 0
    normalized = close.iat[0] * (1 + returns.set_axis(ordinary.date)).cumprod()
    report = pd.DataFrame({'date': normalized.index, 'ticker': SYMBOL, 'adjusted_proxy': normalized.to_numpy(),
                           'source_url': SOURCE, 'raw_sha256': SOURCE_HASH,
                           'evidence': f'NYSE closing mark with total return in pinned PERMNO {PERMNO}.',
                           'trade_allowed': True})
    end = ordinary.date.iat[-1]
    dd = source_prices.set_index('date').sort_index()
    common = dd.join(ordinary.set_index('date').PRC, how='inner').loc[:end].tail(20)
    assert len(common) == 20
    scale = float((common.close / common.PRC).median())
    np.testing.assert_allclose(common.close / scale, common.PRC, rtol=1e-4, atol=.005)
    adjustment = normalized.iat[-1] / dd.at[end, 'adj_close']
    tail = dd.loc[dd.index > end, 'adj_close'] * adjustment
    assert len(tail) > 0 and tail.gt(0).all()
    continuation = pd.DataFrame({
        'date': tail.index, 'ticker': SYMBOL, 'adjusted_proxy': tail.to_numpy(),
        'source_url': 'https://github.com/Johnbrick123/sp500-data', 'raw_sha256': source_prices_hash,
        'evidence': f'DD total-return proxy linked on {end.date()} after 20 common closing marks, scale {scale:.8f}.',
        'trade_allowed': True,
    })
    print(SYMBOL, len(ordinary), ordinary.date.iat[0].date(), close.iat[0],
          end.date(), close.iat[-1], 'linked scale', scale)
    return pd.concat([report, continuation], ignore_index=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('raw_archive', type=Path)
    parser.add_argument('johnbrick_prices', type=Path)
    parser.add_argument('output_csv', type=Path)
    args = parser.parse_args()
    rows = extract(args.raw_archive)
    newer_dd = pd.read_parquet(args.johnbrick_prices, columns=['ticker', 'date', 'close', 'adj_close'],
                               filters=[('ticker', '==', 'DD')])
    with args.johnbrick_prices.open('rb') as source:
        source_prices_hash = hashlib.file_digest(source, 'sha256').hexdigest()
    results = proxy_prices(rows, newer_dd, source_prices_hash)
    assert not results.duplicated(['date', 'ticker']).any()
    results.to_csv(args.output_csv, index=False, date_format='%Y-%m-%d', float_format='%.10f', lineterminator='\n')


if __name__ == '__main__':
    main()
