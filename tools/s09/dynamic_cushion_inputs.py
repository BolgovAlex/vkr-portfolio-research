"""Prepare common market, Treasury fund, and cash proxy inputs for the crisis replay."""

from argparse import ArgumentParser
from decimal import Decimal, localcontext
from math import prod
from pathlib import Path

import pandas as pd

from tools.s07 import defensive_funds as source
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/goal_based_portfolio/dynamic_cushion'
SHY = OUT.parent / 'regime_var/shy_nav_pre2020.csv'
IEF = OUT / 'ief_nav.csv'
CASH = OUT / 'cash_rate.csv'
MARKET = ROOT / 'data/long_history/market/sessions.csv'


def read_market():
    market = pd.read_csv(MARKET, usecols=['date', 'adjusted_close'], parse_dates=['date'])
    market = market.set_index('date').loc['2002-07-22':'2019-12-31']
    assert market.index.is_unique and market.index.is_monotonic_increasing
    return market.rename(columns={'adjusted_close': 'SPY'})


def load():
    funds = []
    for ticker, path in (('SHY', SHY), ('IEF', IEF)):
        values = pd.read_csv(path, parse_dates=['date']).set_index('date', verify_integrity=True)
        funds.append(values.nav_total_return_index.rename(ticker))
    cash = pd.read_csv(CASH, parse_dates=['date']).set_index('date', verify_integrity=True)
    common = read_market().join(funds).join(cash)
    assert common.notna().all().all() and common[['SPY', 'SHY', 'IEF']].gt(0).all().all()
    return common


def extract_ief(raw, sessions):
    parser = source.etree.XMLParser(recover=True, no_network=True, resolve_entities=False)
    workbook = source.etree.fromstring(raw, parser)
    assert {err.type_name for err in parser.error_log} <= {'ERR_NAME_REQUIRED', 'ERR_ENTITYREF_SEMICOL_MISSING'}
    hist = source.dated_rows(workbook, 'Historical', source.HISTORY, 0)
    payouts = source.dated_rows(workbook, 'Distributions', source.DISTRIBUTIONS, 1)
    performance = source.dated_rows(workbook, 'Performance', source.PERFORMANCE, 0, metadata_rows=2)
    assert set(sessions) == {day for day in hist if day <= sessions[-1]}
    month = {}
    rows = [100.]
    with localcontext() as context:
        context.prec = 40
        level = Decimal(100)
        for previous, day in zip(sessions, sessions[1:]):
            term = Decimal(0) if hist[day][2] == '--' else Decimal(hist[day][2])
            expected = Decimal(payouts[day][3]) if day in payouts else Decimal(0)
            assert expected == term
            step = (Decimal(hist[day][1]) + term) / Decimal(hist[previous][1])
            assert abs(step - 1) < Decimal('.05')
            month.setdefault(day.strftime('%Y-%m'), []).append(step)
            level *= step
            rows.append(float(level))
        errors = [abs((prod(month[str(day)[:7]]) - 1) * 100 - Decimal(values[1]))
                  for day, values in performance.items() if '2002-08-01' <= str(day) <= str(sessions[-1])]
    assert max(errors) <= Decimal('.02')
    return rows, {'months_checked': len(errors), 'max_month_error_pp': float(max(errors))}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('ief_workbook', type=Path)
    parser.add_argument('fred_csv', type=Path)
    args = parser.parse_args()
    index = read_market().index
    raw = args.ief_workbook.read_bytes()
    ief, audit = extract_ief(raw, index.date)
    pd.DataFrame({'date': index, 'nav_total_return_index': ief}).to_csv(
        IEF, index=False, date_format='%Y-%m-%d', float_format='%.12f', lineterminator='\n')
    fred = pd.read_csv(args.fred_csv, parse_dates=['observation_date']).set_index('observation_date')
    expiry = fred.loc[:index[-1], 'DGS3MO'].dropna()
    # The decision at the preceding market close may use a rate from before
    # that close. A session lag avoids same-date publication assumptions.
    lagged = expiry.reindex(index, method='ffill').shift()
    lagged.iloc[0] = expiry.loc[:index[0] - pd.Timedelta(days=1)].iloc[-1]
    assert lagged.notna().all() and lagged.ge(0).all()
    daily_rate = (lagged.div(100) - .01).clip(lower=0) / 252
    daily_rate.rename('cash_return').rename_axis('date').to_csv(CASH, float_format='%.12f', lineterminator='\n')
    assert len(load()) == len(index)
    downloads = load_json(source.OUTPUT / 'defensive_funds_manifest.json')['funds']
    save_json(OUT / 'asset_receipt.json', {'ief_workbook_sha256': source.sha256(raw),
        'ief_url': downloads['IEF']['download_url'], 'ief_audit': audit,
        'fred_csv_sha256': source.sha256(args.fred_csv.read_bytes()), 'fred_series': 'https://fred.stlouisfed.org/series/DGS3MO',
        'input_hashes': [file_info(path) for path in (MARKET, SHY, Path(__file__))],
        'outputs': [file_info(path) for path in (IEF, CASH)], 'sessions': len(index)})


if __name__ == '__main__':
    main()
