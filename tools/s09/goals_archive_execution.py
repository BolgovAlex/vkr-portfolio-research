"""Build the pre-2020 coverage-restricted execution sensitivity."""

from pathlib import Path

import numpy as np
import pandas as pd

from tools.stage_close.s03 import ROOT, file_info


STATUS = ROOT / 'research/stages/s04/close_acceptance/status'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
TRADE_DATES = ROOT / 'research/stages/s04/next/trade_dates.csv'
FUND = ROOT / 'research/stages/s04/evidence_r4/funds/quotes_2014.csv'


def scenario_execution(keys, config):
    volume_path = STATUS / 'daily_volume_matches.csv.gz'
    halt_path = STATUS / 'known_execution_halts.csv'
    calendar = pd.read_csv(CALENDAR, dtype=str, usecols=['date']).date
    days = pd.Index(calendar.loc[calendar.between('2018-12-31', '2019-12-31')])
    assert len(days) == config['sessions'] + 1 and days.is_unique
    volumes = pd.read_csv(volume_path)
    volumes = volumes.loc[volumes.day.isin(days[1:]) & volumes.security_id.isin(keys)].copy()
    fields = [col for col in volumes if col.endswith('_total_volume')]
    positive = volumes[fields].fillna(0).gt(0).any(axis=1)
    observed = pd.MultiIndex.from_frame(volumes.loc[positive, ['day', 'security_id']]).drop_duplicates()
    halted = pd.read_csv(halt_path)
    halted = halted.loc[halted.date.isin(days[1:]) & halted.blocks_close.eq(True)]
    breaks = pd.MultiIndex.from_frame(halted[['date', 'security_id']])
    grid = pd.MultiIndex.from_product((days, keys))
    equity_mask = (grid.isin(observed) & ~grid.isin(breaks)).reshape(len(days), len(keys))
    fund_grid = pd.Index(calendar.loc[calendar.between('2013-12-31', '2014-12-31')])
    quotes = pd.read_csv(FUND)
    exact = quotes.loc[quotes.symbol.eq('SHY') & quotes.quote_status.eq('conditional_close_last')
                       & quotes.comparison.eq('exact') & quotes.cta_consolidated_volume_raw.gt(0)]
    fund_mask = fund_grid.isin(exact.date)
    assert len(fund_mask) == len(days)
    fund_mask[0] = False
    trade_map = pd.read_csv(TRADE_DATES, dtype=str).set_index('trade_date')
    settlement_calendar = pd.Index(calendar.loc[calendar.between('2018-12-31', '2020-01-10')])
    releases = settlement_calendar.get_indexer(trade_map.loc[days, 'candidate_first_open_with_proceeds'])
    assert (releases > np.arange(len(days))).all()
    receipt = {'equity_template': ['2018-12-31', '2019-12-31'], 'fund_template': ['2013-12-31', '2014-12-31'],
               'known_close_halts': len(halted), 'equity_positive_keys': int(equity_mask.sum()),
               'equity_days': int(equity_mask.any(axis=1).sum()), 'fund_days': int(fund_mask.sum()),
               'cash_credit_lags': (pd.Series(releases - np.arange(len(days))).value_counts()
                                    .sort_index().to_dict()),
               'scope': 'Calendar-indexed coverage sensitivity. Missing equity evidence blocks the scenario fill '
                        'without being classified as an exchange halt. Both modes preserve the settlement calendar.',
               'inputs': [file_info(path) for path in (volume_path, halt_path, CALENDAR, TRADE_DATES, FUND,
                                                       Path(__file__))]}
    return {'tradable': np.column_stack([equity_mask, fund_mask]), 'sale_pay_day': releases}, receipt
