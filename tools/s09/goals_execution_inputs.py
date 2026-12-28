"""Dated market and accounting inputs for the second goals experiment."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from tools.data_foundation import s04_r4_fund_controls as funds
from tools.s09.goal_history import collect_events
from tools.stage_close.s03 import ROOT, file_info, load_json


FUND_PROXY = ROOT / 'research/studies/drawdown_control/inputs/defensive_funds.csv'


@dataclass(frozen=True)
class FundHistory:
    security_id: str
    prices: np.ndarray
    tradable: np.ndarray
    splits: np.ndarray
    dividends: np.ndarray
    dividend_pay_day: np.ndarray
    receipt: dict


def fund_history(path, ticker='SHY'):
    """Align the endorsed S04 2020 nominal fund quotes with the equity path."""
    calendar = pd.read_csv(funds.CALENDAR, parse_dates=['date'],
                           usecols=['date', 'close_at_utc', 'is_month_end', 'signal_at_utc']).set_index('date')
    dates = path.dates
    assert dates[0] == pd.Timestamp(funds.START) and dates[-1] <= pd.Timestamp(funds.END)
    assert dates.equals(calendar.loc[dates[0]:dates[-1]].index)
    quotes = pd.read_csv(funds.QUOTES, parse_dates=['date'])
    terms = pd.read_csv(funds.TERMS, parse_dates=['ex_date', 'record_date', 'pay_date'])
    terms = terms.loc[terms.ex_date.between(pd.Timestamp(funds.START), pd.Timestamp(funds.END))]
    nominal_calendar = calendar.loc[str(funds.START):str(funds.END)]
    marks, actions, _, _, _, _, halts, positive_volume, _, _ = funds.fund_inputs(
        ticker, quotes, terms, nominal_calendar, {},
    )
    key = funds.FUNDS[ticker]
    prices = marks.xs(key, level='security_id').loc[dates, ['nominal_close_candidate_usd']].to_numpy(float)
    tradable = np.array([[(day, key) in positive_volume and (day, key) not in halts] for day in dates.date])
    tradable[0] = False
    splits, dividends, pay_day, unresolved, recorded = collect_events(dates, calendar.loc[dates[0]:].index,
                                                                    actions, (key,))
    assert not unresolved and len(recorded) == 12 and (splits == 1).all()
    verify = load_json(funds.OUT / 'control_replay_2020.json')
    pinned = {item['path']: item for item in verify['inputs']}
    inputs = [file_info(file) for file in (funds.QUOTES, funds.TERMS, funds.CALENDAR)]
    assert all(pinned[item['path']] == item for item in inputs)
    receipt = {'ticker': ticker, 'security_id': key, 'origin': str(dates[0].date()), 'end': str(dates[-1].date()),
               'dates': len(dates), 'conditional_trade_dates': int(tradable.sum()), 'distributions': recorded,
               'spendability': 'First session after the published pay date; DTC sale schedule follows the stock path.',
               'execution_scope': 'S04 conditional Nasdaq Close/Last with positive regular daily volume. It gives no official auction executable size or priority.',
               'inputs': inputs, 'source_verification': file_info(funds.OUT / 'control_replay_2020.json'),
               'code': [file_info(Path(__file__)), file_info(Path(funds.__file__))]}
    return FundHistory(key, prices, tradable, splits, dividends, pay_day, receipt)


def fund_proxy_history(dates, ticker='SHY'):
    """Read only requested pre-holdout NAV total-return index points."""
    assert max(dates) < pd.Timestamp('2020-01-01')
    table = pd.read_csv(FUND_PROXY, parse_dates=['date'])
    index = table.loc[table.ticker.eq(ticker) & table.date.lt('2020-01-01')].set_index('date', verify_integrity=True)
    index = index.reindex(dates).nav_total_return_index.to_numpy(float)
    assert len(index) == len(dates) and np.isfinite(index).all() and (index > 0).all()
    return index
