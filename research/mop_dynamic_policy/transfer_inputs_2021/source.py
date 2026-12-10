"""Dated 2021 tape and documented event overlays from the archived annual replay."""

from datetime import date
from decimal import Decimal as D

import pandas as pd

from tools.data_foundation.s04_r4_extended_exits import load_r4_inputs
from tools.s09.m03_long_common import ROOT, scenario_windows
from tools.s09.s04_economic_rights import MARK, RightsTape


def source_tape(origin, last, rule):
    stage = load_r4_inputs()
    marks, events, signals, clocks, *rest = stage
    clocks = {day: stamp for day, stamp in clocks.items() if origin <= day <= last}
    signals = {day: frame for day, frame in signals.items() if origin <= day < last
               and pd.Timestamp(frame.next_scheduled_session.iloc[0]).date() <= last}
    marks = marks.loc[pd.IndexSlice[pd.Timestamp(origin):pd.Timestamp(last), :], :]
    stage = marks, {day: rows for day, rows in events.items() if day in clocks}, signals, clocks, *rest
    support = scenario_windows(signals, rule, origin, last)
    return stage, support

VERIFIED_CASH = (
    ('2021-04-20', '526057104', 'LEN', 0.25, '2021-05-05',
     'https://investors.lennar.com/stock-information/dividend-history'),
    ('2021-08-06', '14040H105', 'COF', 1.20, '2021-08-20',
     'https://investor.capitalone.com/news-releases/news-release-details/capital-one-announces-quarterly-dividend-67/'),
    ('2021-09-10', '25179M103', 'DVN', 0.49, '2021-09-30',
     'https://investors.devonenergy.com/investors/press-releases/press-release-details/2021/Devon-Energy-Announces-Fixed-Plus-Variable-Dividend-for-Common-Stockholders-e05ab6690/default.aspx/1000/'),
    ('2021-12-09', '25179M103', 'DVN', 0.84, '2021-12-30',
     'https://investors.devonenergy.com/investors/press-releases/press-release-details/2021/Devon-Energy-Announces-Third-Quarter-Dividend-and-Next-Step-in-Cash-Return-Strategy-with-1.0-Billion-Share-Repurchase-Program/default.aspx'),
    ('2021-12-16', '012653101', 'ALB', 0.39, '2022-01-03',
     'https://www.sec.gov/Archives/edgar/data/915913/000091591321000181/alb-20210930.htm'),
    ('2021-12-30', '670346105', 'NUE', 0.50, '2022-02-11',
     'https://investors.nucor.com/news/news-details/2021/Nucor-Increases-Its-Regular-Quarterly-Cash-Dividend-by-23-and-Announces-New-Share-Repurchase-Program-12-02-2021/default.aspx'),
)

def source_rights(tape):
    marks, events, *rest = tape
    new_events = dict(events)
    for ex_text, cusip, ticker, amount, pay_text, source in VERIFIED_CASH:
        ex = date.fromisoformat(ex_text)
        key = f'CUSIP.{cusip}'
        action = events[ex][key]
        assert action.cash_failure and not action.basis_failure and action.split_ratio == 1
        assert action.event_type == 'dividends' and action.source_symbol == ticker
        if date.fromisoformat(pay_text) > max(tape[3]):
            assert action.event_status == 'payment_outside_development' and action.cash_usd == amount
            assert all(day.year <= 2021 for day in tape[3])
        assert marks.at[(pd.Timestamp(ex), key), MARK] > 0
        amended = action._replace(cash_failure=False, cash_usd=amount,
                                  payable_on=pd.Timestamp(pay_text),
                                  event_evidence=source, event_status='verified_cash_issuer_2021')
        new_events[ex] = {**new_events[ex], key: amended}
    signals, clocks, releases, cta, halts, trades, universe, files = rest
    ex, key = date(2021, 7, 20), 'CUSIP.67066G104'
    previous = date(2021, 7, 19)
    price_col = MARK
    action = new_events[ex][key]
    assert action.source_symbol == 'NVDA' and action.basis_failure and action.event_type == 'splits'
    assert not action.cash_usd
    provider = pd.read_parquet(
        ROOT / 'data/release_v1/prices/daily_panel.parquet',
        columns=['date', 'security_id', 'source_symbol', 'close_provider',
                 'source_split_normalization_factor', 'ohlc_quality_valid'],
        filters=[('security_id', '=', 'US.CIK0001045810.COMMON'), ('source_symbol', '=', 'NVDA'),
                 ('date', '>=', str(previous)), ('date', '<=', str(max(clocks)))],
    ).set_index('date', verify_integrity=True)
    assert set(provider.index) == {str(day) for day in clocks if day >= previous}
    assert provider.ohlc_quality_valid.all()
    factors = provider.source_split_normalization_factor
    assert factors.loc[str(previous)] == 40 and factors.loc[str(ex):].eq(10).all()
    native = (provider.close_provider * factors).round(2)
    assert native.loc[[str(previous), str(ex)]].tolist() == [751.19, 186.12]
    assert abs(D(str(marks.at[(pd.Timestamp(previous), key), price_col])) - D('751.19')) <= D('0.01')
    marks = marks.copy()
    added_keys = set()
    for day, value in native.loc[str(ex):].items():
        loc = pd.Timestamp(day), key
        old = marks.at[loc, price_col] if loc in marks.index else float('nan')
        if pd.isna(old):
            marks.at[loc, price_col] = value
            marks.at[loc, 'quote_status'] = 'supplemental_nominal_valuation_only'
            added_keys.add((loc[0].date(), key))
        else:
            assert abs(D(str(old)) - D(str(value))) <= D('0.01'), (day, old, value)
    marks = marks.sort_index()
    split_receipt = 'https://investor.nvidia.com/files/doc_downloads/doc_faq/06/21/NVIDIA-2021-Stock-Split-FAQ.pdf'
    new_events[ex] = {**new_events[ex], key: action._replace(
        split_ratio=4., basis_failure=False, cash_failure=False, event_evidence=split_receipt,
        event_status='verified_nvda_four_for_one_valuation_only',
    )}
    nvda_dividends = (
        ('2021-08-31', '2021-09-23', 'https://nvidianews.nvidia.com/news/nvidia-announces-financial-results-for-second-quarter-fiscal-2022'),
        ('2021-12-01', '2021-12-23', 'https://www.sec.gov/Archives/edgar/data/1045810/000104581021000160/q3fy22pr.htm'),
    )
    dividends_observed_in_original = []
    for ex_text, pay_text, source in nvda_dividends:
        cash_day = date.fromisoformat(ex_text)
        assert cash_day in clocks
        existing = events.get(cash_day, {}).get(key)
        dividends_observed_in_original.append(bool(existing))
        if existing is not None:
            assert existing.event_type == 'dividends' and not existing.basis_failure and existing.split_ratio == 1
            if not existing.cash_failure:
                assert (existing.cash_usd, existing.payable_on.date()) == (0.04, date.fromisoformat(pay_text))
        base = existing if existing is not None else action
        verified = base._replace(
            date=pd.Timestamp(cash_day), event_type='dividends', split_ratio=1.,
            basis_failure=False, cash_failure=False, cash_usd=.04, payable_on=pd.Timestamp(pay_text),
            event_evidence=source, event_status='verified_post_split_nvda_cash',
        )
        new_events[cash_day] = {**new_events.get(cash_day, {}), key: verified}
    assert dividends_observed_in_original == [True, False]
    amended = marks, new_events, signals, clocks, releases, cta, halts, trades - added_keys, universe, files
    rights = RightsTape(valuation_only=frozenset(added_keys))
    assert len(added_keys) == 116 and not trades & added_keys
    return rights.prepare(amended), rights, {'issuer_cash': VERIFIED_CASH, 'nvda_split': split_receipt,
                                             'valuation_only_count': len(added_keys)}
