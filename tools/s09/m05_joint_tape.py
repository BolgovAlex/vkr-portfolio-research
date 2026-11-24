"""Load a synchronized price-only and cash development tape for M05 diagnostics."""

from argparse import ArgumentParser
from dataclasses import asdict, dataclass
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from tools.s09 import conditional_path_2020 as native
from tools.s09 import released_2020_crosscheck as released
from tools.s09 import wide_2020_first_trade
from tools.stage_close.s03 import ROOT, file_info, load_json


ORIGIN = date(2019, 12, 31)
FIRST = date(2018, 12, 31)
NAME_COUNT = 12
ANCHORS = ROOT / 'research/stage_close/s04_causal/nominal_signal_marks.parquet'
HOLDER = ROOT / 'research/data_foundation/s04/development_daily_paths.parquet'
DAILY = ROOT / 'data/release_v1/prices/daily_panel.parquet'
EVENTS = DAILY.with_name('events.csv.gz')
CONSENSUS = ROOT / 'data/release_v1/dividends/paydates_consensus.csv'
OUT = ROOT / 'research/completion/m05_joint_tape.json'
ATT = 'https://investors.att.com/stock-information/historical-stock-information/historical-common-dividends/att-inc'
ALB = 'https://www.sec.gov/Archives/edgar/data/915913/000091591319000099/R12.htm'
PAYABLE_AFTER_ORIGIN = {
    'A': ('2019-12-30', '0.18', '2020-01-22', 'https://www.agilent.com/about/newsroom/presrel/2019/20nov-gp19025.html'),
    'AAP': ('2019-12-19', '0.06', '2020-01-03',
            'https://companiesmarketcap.com/advance-auto-parts/sec-reports-10q/0001158449-19-000199/'),
    'ALB': ('2019-12-12', '0.3675', '2020-01-02',
            'https://www.albemarle.com/us/en/news/albemarle-corporation-announces-dividend-15'),
    'APD': ('2019-12-31', '1.16', '2020-02-10', 'https://investors.airproducts.com/stock-information'),
}


@dataclass(frozen=True)
class CashEvent:
    ex_index: int
    key: str
    amount: str
    pay_lag: int
    evidence: str


@dataclass(frozen=True)
class JointTape:
    origin: date
    names: tuple
    dates: tuple
    origin_levels: np.ndarray
    history: np.ndarray
    prices: np.ndarray
    events: tuple
    receipts: tuple
    coverage: dict

    def block_starts(self, width):
        if not 1 <= width < len(self.prices):
            return np.empty(0, dtype=int)
        marks_present = np.isfinite(self.prices).all(axis=1)
        return np.flatnonzero(sliding_window_view(marks_present, width + 1).all(axis=1))


def frozen_roster():
    receipt = load_json(wide_2020_first_trade.OUT)
    assert receipt['signal'] == str(ORIGIN) and receipt['future_history_mutation_checked']
    roster = receipt['roster']
    assert roster == sorted(set(roster)) and len(roster) == 268
    return tuple(roster[:NAME_COUNT])


def read_event_terms(anchors, calendar, price_dates):
    raw = pd.read_csv(EVENTS, dtype=str, keep_default_na=False)
    raw = raw.loc[raw.security_id.isin(anchors.v1_security_id) & raw.event_date.gt(str(FIRST))
                  & raw.event_date.le(str(ORIGIN))].sort_values(['event_date', 'source_symbol'])
    dates = pd.read_csv(CONSENSUS, dtype=str, keep_default_na=False).set_index(['provider_symbol', 'ex_date'])
    assert raw.event_type.eq('dividends').all() and not raw.duplicated(['source_symbol', 'event_date']).any()
    security = anchors.reset_index().set_index('v1_security_id').security_id.to_dict()
    cash_events, witnesses = [], {}
    for event in raw.itertuples(index=False):
        row = dates.loc[event.source_symbol, event.event_date]
        assert isinstance(row, pd.Series) and row.digrin_currency_explicit == 'USD'
        assert row.digrin_pay_dates == row.dividendhistory_pay_dates == row.pay_date == event.payment_date
        assert row.reason == 'exact_ex_and_pay_date_agreement'
        nominal = row.dividendhistory_amount_diagnostic
        assert float(nominal) > 0 and event.cash_amount_independent == nominal
        gap = abs(float(event.nominal_amount) - float(nominal))
        evidence = 'two archived sources agree on ex-date and payable date'
        if event.source_symbol == 'T':
            assert nominal == '0.51' and abs(gap - .16524) < .000001
            evidence = ATT
        elif event.source_symbol == 'ALB':
            assert nominal == '0.3675' and gap < .00051
            evidence = ALB
        else:
            assert gap < .00051
        if row.pay_date > str(ORIGIN):
            ex_date, amount, pay_date, primary = PAYABLE_AFTER_ORIGIN[event.source_symbol]
            assert (event.event_date, nominal, row.pay_date) == (ex_date, amount, pay_date)
            evidence = primary
        for source in ('digrin', 'dividendhistory'):
            path = ROOT / row[f'{source}_source_file']
            if path not in witnesses:
                witnesses[path] = file_info(path)
            assert witnesses[path]['sha256'] == row[f'{source}_sha256']
        ex = price_dates.get_loc(pd.Timestamp(event.event_date))
        lag = calendar.get_loc(pd.Timestamp(row.pay_date)) - calendar.get_loc(pd.Timestamp(event.event_date))
        assert lag > 0
        cash_events.append(CashEvent(ex, security[event.security_id], nominal, lag, evidence))
    return tuple(cash_events), tuple(witnesses.values())


def load():
    names = frozen_roster()
    origin = pd.Timestamp(ORIGIN)
    first = pd.Timestamp(FIRST)
    columns = ['date', 'daily_bar_available_at_utc']
    calendar = pd.read_csv(native.s06_scenarios.CALENDAR, usecols=columns, parse_dates=['date']).set_index('date')
    calendar['daily_bar_available_at_utc'] = pd.to_datetime(calendar.daily_bar_available_at_utc, utc=True, format='mixed')
    price_dates = calendar.loc[first:origin].index
    assert len(price_dates) == 253
    anchors = pd.read_parquet(ANCHORS, filters=[('signal_date', '=', origin), ('security_id', 'in', names)])
    anchors = anchors.set_index('security_id', verify_integrity=True).loc[list(names)]
    signal_at, = pd.to_datetime(anchors.signal_at_utc, utc=True).unique()
    assert anchors.nominal_mark_admitted.all() and anchors.v1_security_id.is_unique
    assert anchors.latest_anchor_published_at_utc.le(signal_at).all() and anchors.anchor_count.ge(2).all()
    selected = [('signal_date', '=', origin), ('security_id', 'in', names)]
    admissions = pd.read_parquet(released.ADMISSIONS, filters=selected).merge(
        pd.read_parquet(released.WINDOWS, filters=selected),
        on=['signal_date', 'security_id', 'provider_ticker'], validate='one_to_one',
    )
    bars = pd.read_parquet(released.BARS, filters=[('session_date','>=',first), ('session_date','<=',origin),
                                                 ('provider_ticker','in',anchors.source_symbol.to_list())])
    retained, signal_levels = released.month_inputs(anchors, origin, len(price_dates), admissions, bars, calendar)
    retained = retained.set_index('security_id', verify_integrity=True).loc[list(names)]
    assert retained.provider_ticker.eq(anchors.source_symbol).all()
    assert signal_levels.index.equals(price_dates)
    history = np.ascontiguousarray(signal_levels[retained.provider_ticker].to_numpy())
    assert np.isfinite(history).all() and (history > 0).all()

    columns = ['date', 'security_id', 'source_symbol', 'close_provider', 'analytical_admitted', 'volume',
               'source_kind', 'source_split_normalization_factor', 'daily_bar_available_at_utc']
    archived = pd.read_parquet(DAILY, columns=columns, filters=[
        ('date','>=',str(FIRST)), ('date','<=',str(ORIGIN)), ('security_id','in',anchors.v1_security_id.to_list()),
    ]).rename(columns={'security_id': 'release_id'})
    archive = archived.merge(anchors.reset_index(), left_on=['release_id','source_symbol'],
                             right_on=['v1_security_id','source_symbol'], validate='many_to_one')
    assert len(archive) == len(price_dates) * len(names)
    assert archive.analytical_admitted.all() and archive.volume.gt(0).all() and archive.source_kind.eq('yahoo_1d').all()
    assert pd.to_datetime(archive.daily_bar_available_at_utc, utc=True).le(signal_at).all()
    assert archive.groupby('security_id').source_split_normalization_factor.nunique().eq(1).all()
    assert np.allclose(archive.source_split_normalization_factor, archive.provider_to_nominal_scale, rtol=.0005, atol=0)
    archive['date'] = pd.to_datetime(archive.date)
    archive['price'] = (archive.close_provider * archive.provider_to_nominal_scale).round(2)
    prices = archive.pivot(index='date', columns='security_id', values='price').reindex(index=price_dates, columns=names)
    assert np.isfinite(prices).all().all() and prices.gt(0).all().all()
    np.testing.assert_array_equal(prices.iloc[-1], anchors.close_nominal_candidate_usd)

    held = pd.read_parquet(HOLDER, filters=[('date','>=',first), ('date','<=',origin), ('security_id','in',names)])
    witnesses = held.merge(archive[['date','security_id','price']], on=['date','security_id'], validate='many_to_one')
    compare = witnesses.dropna(subset='nominal_close_candidate_usd')
    np.testing.assert_array_equal(compare.nominal_close_candidate_usd.to_numpy(), compare.price.to_numpy())
    held_supported = (compare.groupby('date').security_id.nunique() == len(names)).reindex(price_dates, fill_value=False)
    original_blocks = int(sliding_window_view(held_supported.to_numpy(), 22).all(axis=1).sum())
    cash_events, receipts = read_event_terms(anchors, calendar.index, price_dates)
    assert len(cash_events) == 40
    files = (wide_2020_first_trade.OUT, ANCHORS, HOLDER, DAILY, EVENTS, CONSENSUS, released.ADMISSIONS,
             released.WINDOWS, released.BARS, native.s06_scenarios.CALENDAR)
    coverage = {'nominal_holder_overlap_rows_equal_to_cent': len(compare), 'native_holder_price_blocks_21': original_blocks,
                'origin_tickers': retained.provider_ticker.to_list(), 'cash_events': len(cash_events)}
    return JointTape(ORIGIN, names, tuple(price_dates.date), prices.iloc[-1].to_numpy(copy=True), history,
                     np.ascontiguousarray(prices.to_numpy()), cash_events, (*map(file_info, files), *receipts), coverage)


def report(tape):
    return {
        'scope': 'Prespecified 12-name fixed-origin pilot. The dated archive is a conditional nominal proxy, using the S04 origin scale and retrospective v1 price capture.',
        'first_close': str(tape.dates[0]), 'origin': str(tape.origin), 'security_ids': list(tape.names),
        'signal_history': 'Published S02 253 adjusted closes through the origin, for signal estimation only.',
        'scenarios': 'Price-only adjacent returns with explicit cash entitlement on ex-date and native S04 cash posting after orders on the payable session.',
        'coverage': tape.coverage, 'closes': len(tape.prices),
        'overlapping_blocks': {str(width): len(tape.block_starts(width)) for width in (21,63,252)},
        'nonoverlapping_examples': {str(width): (len(tape.prices)-1)//width for width in (21,63,252)},
        'cash_events': [{**asdict(row), 'source_ex_date': str(tape.dates[row.ex_index])} for row in tape.events],
        'price_level_sha256': sha256(tape.prices.tobytes()).hexdigest(),
        'signal_history_sha256': sha256(tape.history.tobytes()).hexdigest(),
        'inputs': tape.receipts, 'code': file_info(Path(__file__)),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(report(load()), indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    if args.check:
        assert OUT.read_text(encoding='utf-8') == payload
        print('PASS: M05 joint nominal and cash tape')
    else:
        OUT.write_text(payload, encoding='utf-8')


if __name__ == '__main__':
    main()
