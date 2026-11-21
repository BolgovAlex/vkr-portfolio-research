"""Run the fixed 1990-2026 retrospective equal-weight control."""

from argparse import ArgumentParser
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import json

import numpy as np
import pandas as pd

from tools.long_history.data_gap_register import END, EXITS, FLAGS, MEMBERS, OUT, PRICES, ROOT, START, xcals
from tools.stage_close.s03 import file_info


OUT_RUN = ROOT / 'research/s09_wide_1990'
PROTOCOL = OUT_RUN / 'protocol.json'
EVENTS = OUT_RUN / 'events.csv'
VERIFIED_ROUND3 = OUT_RUN / 'verified_exit_round3.csv'
EVENT_SUPPLEMENTS = tuple(OUT_RUN / name for name in ('additional_events.csv', 'large_exit_events.csv',
                                                     'early_large_exits.csv', 'verified_early_exits.csv',
                                                     'verified_exit_round2.csv')) + (VERIFIED_ROUND3,)
BLOCKS = OUT / 'inactive_keys.csv'
TERMINAL = OUT / 'terminal_gap_events.csv'
OTC = OUT / 'otc_transition_marks.csv'
DISPOSITIONS = OUT / 'missing_close_dispositions.csv'
CBE = OUT / 'cbe_fund_marks.csv'
PRICE_SUPPLEMENTS = tuple(OUT_RUN / name for name in ('extra_prices.csv', 'large_exit_prices.csv',
                                                     'verified_exit_prices.csv', 'verified_exit_prices_round3.csv'))
EPS = 1e-7


@dataclass(frozen=True)
class Event:
    event_id: str
    date: int
    old: int
    anchor: int
    price: float
    cash: float
    child: int | None
    ratio: float
    child_anchor: int
    child_price: float
    stock_not_before: int
    cash_not_before: int
    contingent_cash: bool
    cash_after_stock: bool = False


@dataclass
class StockRight:
    event_id: str
    child: int
    shares: float
    amount: float
    anchor: int
    nominal: float
    release_at: int
    scale: float = 0
    current: bool = False


def load_market(end):
    sessions = xcals.get_calendar('XNYS', start='1989-01-01', end='2026-12-31').sessions_in_range(
        START, end).tz_localize(None)
    spans = pd.read_parquet(MEMBERS)
    spans = spans.loc[spans.start.le(sessions[-1]) & (spans.end.isna() | spans.end.gt(sessions[0]))]
    event_files = [EVENTS, *(path for path in EVENT_SUPPLEMENTS if path.exists())]
    terms = pd.concat([pd.read_csv(path, dtype=str, keep_default_na=False) for path in event_files])
    assert terms.event_id.is_unique
    tickers = pd.Index(sorted(set(spans.ticker) | set(terms.old_ticker) | (set(terms.successor_ticker) - {''})))
    dates = pd.Index(sessions)
    rows = pd.read_parquet(PRICES, columns=['date', 'ticker', 'adj_close', 'source'],
                           filters=[('ticker', 'in', tickers.tolist()), ('date', '>=', START), ('date', '<=', end)])
    assert not rows.duplicated(['date', 'ticker']).any()
    rows = rows.loc[rows.adj_close.gt(0) & np.isfinite(rows.adj_close) & rows.source.ne('carried-patch')]
    assert rows.source.notna().all()
    days, ids = dates.get_indexer(rows.date), tickers.get_indexer(rows.ticker)
    assert (ids >= 0).all()
    valid = days >= 0
    quote = np.full((len(dates), len(tickers)), np.nan, dtype=float)
    quote[days[valid], ids[valid]] = rows.adj_close.to_numpy()[valid]
    mark_only = np.zeros_like(quote, dtype=bool)
    for price_path in PRICE_SUPPLEMENTS:
        if not price_path.exists():
            continue
        extra = pd.read_csv(price_path, parse_dates=['date'])
        assert extra.trade_allowed.dtype == bool
        for row in extra.itertuples():
            if row.date <= end and row.ticker in tickers:
                day, ticker = dates.get_loc(row.date), tickers.get_loc(row.ticker)
                assert np.isnan(quote[day, ticker]) and row.adjusted_proxy > 0
                quote[day, ticker] = row.adjusted_proxy
                mark_only[day, ticker] = not bool(row.trade_allowed)
    present = np.zeros_like(quote, dtype=bool)
    for row in spans.itertuples():
        lo = dates.searchsorted(row.start)
        hi = len(dates) if pd.isna(row.end) else dates.searchsorted(row.end)
        member = tickers.get_loc(row.ticker)
        assert not present[lo:hi, member].any()
        present[lo:hi, member] = True
    for path, field in ((FLAGS, 'ticker'), (BLOCKS, 'archive_ticker')):
        blocked = pd.read_csv(path, usecols=[field, 'date'], parse_dates=['date'])
        days, ids = dates.get_indexer(blocked.date), tickers.get_indexer(blocked[field])
        matches = (days >= 0) & (ids >= 0)
        quote[days[matches], ids[matches]] = np.nan
    for row in pd.read_csv(DISPOSITIONS, dtype=str, keep_default_na=False).itertuples():
        if row.archive_ticker not in tickers:
            continue
        instrument = tickers.get_loc(row.archive_ticker)
        lo = dates.searchsorted(pd.Timestamp(row.first_session))
        hi = dates.searchsorted(pd.Timestamp(row.last_session), side='right')
        stop = row.first_inactive_regular_session or row.economic_inactive_from_session
        if stop:
            quote[dates.searchsorted(pd.Timestamp(stop)):, instrument] = np.nan
        quote[lo:hi, instrument] = np.nan
        if row.disposition == 'nominal_close_cross_checked' and lo < len(dates):
            fund = pd.read_csv(CBE).iloc[0]
            assert pd.Timestamp(fund.as_of_date) == dates[lo] and pd.Timestamp(fund.prior_as_of_date) == dates[lo - 1]
            assert np.isfinite(quote[lo - 1, instrument])
            quote[lo, instrument] = quote[lo - 1, instrument] * fund.unit_price / fund.prior_unit_price
    for row in pd.read_csv(EXITS, parse_dates=['last_trade', 'last_member_day']).itertuples():
        if row.ticker in tickers:
            lo = dates.searchsorted(row.last_trade, side='right')
            hi = dates.searchsorted(row.last_member_day, side='right')
            quote[lo:hi, tickers.get_loc(row.ticker)] = np.nan
    for ticker, first, last in (('EHC', '2003-03-19', '2006-10-25'),
                                ('SIVB', '2023-03-10', str(end.date())),
                                ('SBNY', '2023-03-13', str(end.date()))):
        if ticker in tickers:
            mark_only[dates.searchsorted(pd.Timestamp(first)):dates.searchsorted(pd.Timestamp(last), side='right'),
                      tickers.get_loc(ticker)] = True
    events = defaultdict(list)

    def idx(value):
        return int(dates.searchsorted(pd.Timestamp(value))) if value else -1

    for row in terms.itertuples():
        if row.key_kind not in {'cash_merger', 'stock_merger', 'mixed_merger', 'cash_and_cvr'}:
            continue
        if not (row.old_anchor_date and row.old_price and
                (not row.successor_ticker or (row.successor_anchor_date and row.successor_price))):
            continue
        loc = idx(row.effective_date)
        if loc >= len(dates):
            continue
        old = tickers.get_loc(row.old_ticker)
        child = tickers.get_loc(row.successor_ticker) if row.successor_ticker else None
        event = Event(row.event_id, loc, old, idx(row.old_anchor_date), float(row.old_price),
                      float(row.cash_per_share or 0), child, float(row.successor_ratio or 0),
                      idx(row.successor_anchor_date), float(row.successor_price or 0),
                      idx(row.stock_delivery_not_before), idx(getattr(row, 'cash_credit_not_before', '')),
                      row.key_kind == 'cash_and_cvr', getattr(row, 'cash_after_stock', '') == 'true')
        assert event.anchor < event.date and event.price > 0
        assert (event.child is not None) == bool(event.ratio)
        if event.child is not None:
            assert event.child != old and event.child_price > 0 and event.child_anchor >= 0
        events[loc].append(event)
        quote[loc:, old] = np.nan

    transition = pd.read_csv(TERMINAL, dtype=str, keep_default_na=False)
    transition = transition[transition.note.str.startswith('venue_transition_unresolved')]
    otc = pd.read_csv(OTC, parse_dates=['date'])
    external = defaultdict(list)
    for row in transition.itertuples():
        if row.archive_ticker not in tickers:
            continue
        instrument = tickers.get_loc(row.archive_ticker)
        first = idx(row.first_inactive_regular_session)
        anchor = idx(row.confirmed_last_trade)
        nominal = float(row.mark_source.split('PRC ', 1)[1].split()[0].rstrip('.'))
        quote[first:, instrument] = np.nan
        for mark in otc.loc[otc.archive_ticker.eq(row.archive_ticker)].itertuples():
            visible = mark.date + pd.Timedelta(days=1) if row.archive_ticker == 'WAMUQ-201203' else mark.date
            if visible <= end and pd.notna(mark.observed_mark_usd):
                external[dates.get_loc(visible)].append((instrument, anchor, mark.observed_mark_usd / nominal))
    return dates, tickers, quote, mark_only, present, events, external


def simulate(market, protocol, lag):
    dates, tickers, quotes, mark_only, members, events, external = market
    fee_rate = protocol['commission_per_side']
    cash = float(protocol['initial_cash'])
    cash_rights = []
    stock_rights = []
    stock_delivery_day = {}
    posted = []
    value = np.zeros(len(tickers))
    quoted = np.full(len(tickers), np.nan)
    last_seen = np.full(len(tickers), -1)
    peak_stale = np.zeros(len(tickers))
    first_unpriced = np.full(len(tickers), -1)
    stale_days = np.zeros(len(tickers), dtype=int)
    pending = np.zeros(len(tickers), dtype=bool)
    sells_requested = np.zeros(len(tickers), dtype=bool)
    daily = []
    for day, date in enumerate(dates):
        prices = quotes[day]
        economic = np.isfinite(prices)
        tradable = economic & ~mark_only[day]
        marked = economic & np.isfinite(quoted) & (value > EPS)
        value[marked] *= prices[marked] / quoted[marked]
        quoted[economic] = prices[economic]
        last_seen[economic] = day
        for ticker, anchor, ratio in external.get(day, ()):
            if value[ticker] > EPS and last_seen[ticker] == anchor:
                value[ticker] *= ratio
                economic[ticker] = True
        for event in events.get(day, ()):
            old_value = value[event.old]
            shares = 0.
            if old_value > EPS and last_seen[event.old] != event.anchor:
                posted.append((date, event.event_id, 'anchor_unavailable', old_value, 0))
                old_value = 0.
            if old_value > EPS:
                shares = old_value / event.price
                value[event.old] = 0
            # A previously acquired but uncredited successor can also be converted.
            converted_rights = [right for right in stock_rights if right.child == event.old]
            for right in converted_rights:
                stock_rights.remove(right)
                shares += right.shares
                old_value += right.amount
                posted.append((date, event.event_id, 'prior_stock_right_converted', right.amount, right.shares))
            if shares <= EPS:
                continue
            settlement_day = day + lag if lag >= 0 else len(dates) + 1
            amount = shares * event.cash
            if amount:
                cash_rights.append((max(settlement_day, event.cash_not_before), event.event_id, amount,
                                    event.cash_after_stock))
                posted.append((date, event.event_id, 'cash_right', amount, shares))
            if event.contingent_cash:
                posted.append((date, event.event_id, 'unvalued_contingent_right', 0, shares))
            if event.child is not None:
                qty = shares * event.ratio
                stock_rights.append(StockRight(event.event_id, event.child, qty, max(old_value - amount, 0),
                                               event.child_anchor, event.child_price,
                                               max(settlement_day, event.stock_not_before)))
                posted.append((date, event.event_id, 'stock_right', 0, qty))

        for right in stock_rights:
            if right.anchor <= day and not right.scale and np.isfinite(quotes[right.anchor, right.child]):
                right.scale = right.nominal / quotes[right.anchor, right.child]
            right.current = bool(right.scale and economic[right.child])
            if right.current:
                right.amount = right.shares * right.scale * prices[right.child]
        if day:
            sells_requested |= members[day - 1] & ~members[day]
            sells_requested &= ~(members[day] & ~members[day - 1])
        sells_requested &= value > EPS
        target = value.copy()
        target[tradable & sells_requested] = 0
        if pending.any():
            executable = tradable & ~sells_requested
            liquid = cash + value[tradable].sum()
            target[executable] = 0
            target[pending & executable] = liquid / pending.sum()
        delta = target - value
        sell = np.maximum(-delta, 0)
        buy = np.maximum(delta, 0)
        available = cash + sell.sum() * (1 - fee_rate)
        if buy.sum():
            buy *= min(1, available / (buy.sum() * (1 + fee_rate)))
        assert not ((sell + buy)[~tradable] > EPS).any()
        fee = fee_rate * (sell.sum() + buy.sum())
        cash_delta = sell.sum() - buy.sum() - fee
        total_before = cash + value.sum()
        value += buy - sell
        cash += cash_delta
        assert cash >= -EPS and value.min() >= -EPS
        assert abs(cash + value.sum() + fee - total_before) <= max(EPS, total_before * 1e-12)
        cash = max(cash, 0)
        remaining_stock = []
        for right in stock_rights:
            if right.release_at <= day and right.current:
                value[right.child] += right.amount
                stock_delivery_day[right.event_id] = day
                if not members[day, right.child]:
                    sells_requested[right.child] = True
                posted.append((date, right.event_id, 'stock_credit_after_trades', right.amount, right.shares))
            else:
                remaining_stock.append(right)
        stock_rights = remaining_stock
        remaining_cash = []
        for due, event_id, amount, after_stock in cash_rights:
            delivered_earlier = stock_delivery_day.get(event_id, day) < day
            if due <= day and (not after_stock or delivered_earlier):
                cash += amount
                posted.append((date, event_id, 'cash_credit_after_trades', amount, 0))
            else:
                remaining_cash.append((due, event_id, amount, after_stock))
        cash_rights = remaining_cash
        stale_held = (value > EPS) & ~economic
        peak_stale[stale_held] = np.maximum(peak_stale[stale_held], value[stale_held])
        first_unpriced[stale_held & (first_unpriced < 0)] = day
        stale_days[stale_held] += 1
        stale = value[~economic].sum() + sum(right.amount for right in stock_rights if not right.current)
        locked = sum(amount for _, _, amount, _ in cash_rights) + sum(right.amount for right in stock_rights)
        nav = cash + value.sum() + locked
        assert nav > 0 and 0 <= stale <= nav + EPS
        daily.append((date, lag, nav, nav - stale, cash, locked, stale, int((value > EPS).sum()),
                      int(((value > EPS) & ~economic).sum()), int(((sell + buy) > EPS).sum()),
                      buy.sum() + sell.sum(), fee, int(pending.sum())))
        # A truncated run has the same decisions on all shared dates.
        calendar_month_end = date == date + pd.offsets.BMonthEnd(0)
        if day + 1 < len(dates):
            calendar_month_end = dates[day + 1].month != date.month
        pending = (members[day] & tradable) if day == 0 or calendar_month_end else np.zeros_like(pending)
    unresolved = [(tickers[i], dates[first_unpriced[i]], dates[last_seen[i]], stale_days[i], peak_stale[i],
                   value[i] if stale_held[i] else 0)
                  for i in np.flatnonzero(stale_days)]
    return (pd.DataFrame(daily, columns=['date', 'lag', 'nav', 'stress_nav', 'cash', 'locked', 'stale',
                                        'positions', 'stale_positions', 'trades', 'gross_traded', 'fee', 'target_count']),
            pd.DataFrame(posted, columns=['date', 'event_id', 'posting', 'usd', 'shares']).assign(lag=lag),
            pd.DataFrame(unresolved, columns=['ticker', 'first_unpriced', 'last_quote', 'stale_sessions',
                                              'peak_stale_usd', 'end_stale_usd']).assign(lag=lag))


def stats(frame, name, base, stress_base):
    nav = pd.concat([pd.Series([base]), frame.nav.reset_index(drop=True)], ignore_index=True)
    ret = nav.pct_change().dropna()
    losses = -(nav / nav.shift(252) - 1).dropna()
    stress = pd.concat([pd.Series([stress_base]), frame.stress_nav.reset_index(drop=True)], ignore_index=True)
    stress_losses = -(stress / stress.shift(252) - 1).dropna()
    return {'period': name, 'lag': int(frame.lag.iat[0]), 'sessions': len(frame),
            'end_nav': float(nav.iat[-1]), 'cagr': float((nav.iat[-1] / base) ** (252 / len(frame)) - 1),
            'max_drawdown': float((nav / nav.cummax() - 1).min()), 'volatility': float(ret.std() * np.sqrt(252)),
            'empirical_252d_var_99': float(losses.quantile(.99)) if len(losses) else None,
            'stress_end_nav': float(stress.iat[-1]),
            'stress_cagr': float((stress.iat[-1] / stress_base) ** (252 / len(frame)) - 1),
            'stress_max_drawdown': float((stress / stress.cummax() - 1).min()),
            'stress_empirical_252d_var_99': float(stress_losses.quantile(.99)) if len(stress_losses) else None,
            'fees': float(frame.fee.sum()), 'trade_count': int(frame.trades.sum()),
            'gross_turnover_per_year': float((frame.gross_traded.to_numpy() / nav.iloc[:-1].to_numpy()).mean() * 252),
            'peak_stale_fraction': float((frame.stale / frame.nav).max()),
            'end_stale_fraction': float((frame.stale / frame.nav).iat[-1]),
            'min_target_count': int(frame.loc[frame.target_count.gt(0), 'target_count'].min()),
            'max_target_count': int(frame.target_count.max())}


def check_added_events(path, postings, calendar, lag):
    """Check rights and spendability for the documented overlay on the primary replay."""
    terms = pd.read_csv(path, dtype=str, keep_default_na=False)
    trace = postings.loc[postings.event_id.isin(terms.event_id)]
    assert set(trace.event_id) == set(terms.event_id)
    assert not trace.duplicated(['event_id', 'posting']).any()
    for event in terms.itertuples():
        rows = trace.loc[trace.event_id.eq(event.event_id)].set_index('posting')
        effective_session_index = calendar.searchsorted(pd.Timestamp(event.effective_date))
        risk_date = calendar[effective_session_index]
        first_credit_date = calendar[effective_session_index + lag]
        assert 'anchor_unavailable' not in rows.index
        for leg, floor in [('cash', event.cash_credit_not_before), ('stock', event.stock_delivery_not_before)]:
            right, credit = leg + '_right', leg + '_credit_after_trades'
            exists = float(event.cash_per_share or 0) > 0 if leg == 'cash' else bool(event.successor_ticker)
            assert (right in rows.index) == (credit in rows.index) == exists
            if exists:
                assert rows.at[right, 'date'] == risk_date and rows.at[credit, 'date'] >= first_credit_date
                if floor:
                    assert rows.at[credit, 'date'] >= pd.Timestamp(floor)
                if leg == 'cash':
                    assert np.isclose(rows.at[right, 'usd'],
                                      rows.at[right, 'shares'] * float(event.cash_per_share))
                    assert rows.at[credit, 'usd'] == rows.at[right, 'usd']
                else:
                    assert rows.at[credit, 'shares'] == rows.at[right, 'shares']
    return {'events': len(terms), 'primary_lag': lag, 'posting_counts': trace.posting.value_counts().to_dict()}


def main():
    args = ArgumentParser(description=__doc__)
    args.add_argument('--check', action='store_true')
    options = args.parse_args()
    protocol = json.loads(PROTOCOL.read_text(encoding='utf8'))
    market = load_market(END)
    assert len(market[0]) == 9286
    daily, posting, stale, results = [], [], [], []
    for lag in protocol['settlement_lags']:
        trace, events, missing = simulate(market, protocol, lag)
        assert trace.date.tolist() == list(market[0]) and trace.nav.gt(0).all()
        daily.append(trace)
        posting.append(events)
        stale.append(missing)
        first = trace.date.lt('2022-01-01')
        results.extend([stats(trace, 'full', protocol['initial_cash'], protocol['initial_cash']),
                        stats(trace.loc[first], '1990-2021', protocol['initial_cash'], protocol['initial_cash']),
                        stats(trace.loc[~first], '2022-2026', trace.loc[first, 'nav'].iat[-1],
                              trace.loc[first, 'stress_nav'].iat[-1])])
    primary = daily[protocol['settlement_lags'].index(protocol['primary_lag'])]
    cut = int(market[0].searchsorted(pd.Timestamp('2021-12-31'), side='right'))
    dates, tickers, quote, mark_only, present, events, external = market
    short = (dates[:cut], tickers, quote[:cut], mark_only[:cut], present[:cut], events, external)
    prefix, prefix_posting, _ = simulate(short, protocol, protocol['primary_lag'])
    pd.testing.assert_frame_equal(primary.iloc[:cut], prefix, check_exact=True)
    primary_posting = posting[protocol['settlement_lags'].index(protocol['primary_lag'])]
    pd.testing.assert_frame_equal(primary_posting.loc[primary_posting.date.le(dates[cut - 1])], prefix_posting,
                                  check_exact=True)
    inputs = [PROTOCOL, EVENTS, PRICES, MEMBERS, FLAGS, EXITS, BLOCKS, TERMINAL, OTC, DISPOSITIONS, CBE, Path(__file__)]
    inputs.extend(path for path in (*PRICE_SUPPLEMENTS, *EVENT_SUPPLEMENTS) if path.exists())
    result = {'protocol': protocol['id'], 'calendar_sessions': len(market[0]), 'prefix_sessions': cut,
              'input_hashes': [file_info(path) for path in inputs], 'metrics': results}
    if VERIFIED_ROUND3.exists():
        result['verified_round3_postings'] = check_added_events(VERIFIED_ROUND3, primary_posting, dates,
                                                               protocol['primary_lag'])
    tables = {'daily.csv': pd.concat(daily, ignore_index=True), 'postings.csv': pd.concat(posting, ignore_index=True),
              'stale_positions.csv': pd.concat(stale, ignore_index=True)}
    artifacts = {name: frame.to_csv(index=False, float_format='%.10f', lineterminator='\n')
                 for name, frame in tables.items()}
    artifacts['result.json'] = json.dumps(result, indent=2, ensure_ascii=False) + '\n'
    for name, body in artifacts.items():
        dest = OUT_RUN / name
        if options.check:
            assert dest.read_bytes() == body.encode('utf8'), name
        else:
            dest.write_bytes(body.encode('utf8'))
    print(pd.DataFrame(results).to_string(index=False))
    print(pd.concat(posting).groupby(['lag', 'posting']).size().to_string())


if __name__ == '__main__':
    main()
