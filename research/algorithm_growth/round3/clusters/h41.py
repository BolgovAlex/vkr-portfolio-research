"""Chronological H41 cluster-cap experiment with a shuffled-label placebo."""
from __future__ import annotations

import argparse
from decimal import Decimal as D, ROUND_FLOOR
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import cut_tree, linkage
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.spatial.distance import squareform

HERE = Path(__file__).resolve().parent
PROTOCOL = HERE / 'h41_protocol.json'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def book_inputs(date, book, calendar, workspace):
    entry = workspace / 'evidence' / book
    inputs = workspace / 'hyp_execution/inputs'
    archive = workspace / 'archive_root/.research_work/long_history'
    raw = json.load(gzip.open(entry))
    methods = raw['methods'] if book.startswith('holding') else raw['pvh_cases']['2020-03-19']['methods']
    case = methods['equal']
    signal, orders = case['orders_common'][0]
    assert date == signal and all(D(q) > 0 for _, q, _ in orders)
    decision = case['decisions'][signal]
    capital = D(decision['signal_nav_usd'])
    position = calendar.index.get_loc(pd.Timestamp(date))
    dates = calendar.index[position-252:position+22]
    assert len(dates) == 274
    filters = [('signal_date', '=', pd.Timestamp(date))]
    releases = pd.read_parquet(inputs / 'admissions.parquet', filters=filters).merge(
        pd.read_parquet(inputs / 'windows.parquet', filters=filters),
        on=['signal_date', 'security_id', 'provider_ticker'], validate='one_to_one',
    ).merge(pd.read_parquet(inputs / 'marks.parquet', filters=filters),
            on=['signal_date', 'security_id'], suffixes=('', '_nominal'), validate='one_to_one').set_index('security_id')
    window = releases[releases.nominal_mark_admitted & (releases.first_session <= dates[0])]
    signal_time = pd.to_datetime(window.signal_at_utc, utc=True, format='mixed')
    fields = ('membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc', 'latest_anchor_published_at_utc')
    for column in fields:
        assert (pd.to_datetime(window[column], utc=True, format='mixed') <= signal_time.loc[window.index]).all()
    assert (pd.to_datetime(calendar.loc[dates[:253], 'daily_bar_available_at_utc'], utc=True, format='mixed') <= signal_time.min()).all()
    kept = [row for row in orders if row[0] in window.index]
    ids = [row[0] for row in kept]
    ticker = window.loc[ids, 'provider_ticker'].tolist()
    nominal = [D(str(x)) for x in window.loc[ids, 'close_nominal_candidate_usd']]
    limits = [D(p) for _, _, p in kept]
    assert len(ticker) == len(set(ticker))
    assert all((p * D('1.05')).quantize(D('.01'), rounding=ROUND_FLOOR) == q
               for p, q in zip(nominal, limits, strict=True))
    prices_file = archive / 'prices/johnbrick_prices.parquet'
    flags_file = archive / 'universe/source/johnbrick_no_trade_days.csv'
    raw_quotes = pd.read_parquet(prices_file, columns=['date', 'ticker', 'close', 'adj_close', 'source'], filters=[
        ('date', '>=', dates[0]), ('date', '<=', dates[-1]), ('ticker', 'in', ticker),
    ])
    no_trade = pd.read_csv(flags_file, usecols=['date', 'ticker'], parse_dates=['date']).drop_duplicates()
    quotes = raw_quotes.merge(no_trade.assign(no_trade=True), on=['date', 'ticker'], how='left', validate='one_to_one')
    valid = (quotes.no_trade.isna() & quotes.source.isin(('yahoo', 'tiingo', 'crsp', 'kaggle', 'wiki'))
             & np.isfinite(quotes.close) & (quotes.close > 0) & np.isfinite(quotes.adj_close) & (quotes.adj_close > 0))
    quotes = quotes[valid]
    marks = quotes.pivot(index='date', columns='ticker', values='adj_close').reindex(index=dates, columns=ticker)
    sources = quotes.pivot(index='date', columns='ticker', values='source').reindex(index=dates, columns=ticker)
    usable = (marks.iloc[:253].notna().all() & (sources.iloc[:253].nunique() == 1)).to_numpy()
    chosen_ids = np.asarray(ids)[usable]
    chosen_tickers = np.asarray(ticker)[usable]
    values = marks.to_numpy()[:, usable]
    m = np.array([float(p / capital) for p in nominal])[usable]
    c = np.array([float((l * D('1.0003') - p) / capital)
                  for l, p in zip(limits, nominal, strict=True)])[usable]
    qmax = np.array([int(D(q)) for _, q, _ in kept])[usable]
    next_date = next(x for x in case['decisions'] if x > date)
    next_admission = pd.read_parquet(inputs / 'admissions.parquet',
                                     filters=[('signal_date', '=', pd.Timestamp(next_date))])
    identities = set(zip(next_admission.security_id, next_admission.provider_ticker, strict=True))
    future = np.array([(i, t) in identities for i, t in zip(chosen_ids, chosen_tickers, strict=True)])
    future &= np.isfinite(values[252:]).all(axis=0) & (sources.iloc[252:].nunique().to_numpy()[usable] == 1)
    return {'book_sha256': sha(entry), 'archived_orders': len(orders), 'eligible_orders': len(qmax),
            'future_end': str(dates[-1].date()), 'holdout_dates': [str(dates[i].date()) for i in (189, 210, 231, 252)]}, values, m, c, qmax, future


def solve(mark, costs, caps, uniform, training, groups=None):
    total = float(uniform @ mark)
    rows = [mark, mark + costs]
    lower = [total * .999, -np.inf]
    upper = [total, float(uniform @ (mark + costs)) + .0001]
    per_name = np.minimum(caps, np.floor((2 * np.max(uniform * mark)) / mark))
    losses = []
    for block in training:
        gains = block * mark - costs
        mean = gains.mean(axis=0)
        rows.append(mean)
        lower.append(float(uniform @ mean) - .0005)
        upper.append(np.inf)
        losses.append(np.maximum(0., -gains).max(axis=0))
    if groups is not None:
        for group in range(5):
            row = mark * (groups == group)
            rows.append(row)
            lower.append(-np.inf)
            upper.append(float(uniform @ row) + .02 * total)
    assert np.all(uniform <= per_name)
    result = milp(np.mean(losses, axis=0), integrality=np.ones(len(mark)), bounds=Bounds(0, per_name),
                  constraints=LinearConstraint(rows, lower, upper),
                  options={'time_limit': 12, 'mip_rel_gap': .005})
    if result.x is None:
        return None, {'status': int(result.status)}
    q = np.rint(result.x).astype(int)
    assert np.abs(result.x - q).max() < 1e-5 and np.all((0 <= q) & (q <= per_name))
    assert np.all(np.asarray(rows) @ q <= np.array(upper) + 1e-8)
    assert np.all(np.asarray(rows) @ q >= np.array(lower) - 1e-8)
    return q, {'status': int(result.status), 'gap': float(result.mip_gap),
               'relative_active_loss_objective': float(result.fun)}


def test_stats(ret, quantity, mark, cost, labels):
    invested = quantity * mark
    expense = quantity * cost
    per_order = ret * invested - expense
    ordinary_loss = np.maximum(-per_order, 0).sum(axis=1)
    shocked_losses = []
    for label in np.unique(labels):
        stressed = (ret + 1.) * np.where(labels == label, .75, 1.) - 1.
        shocked_losses.append(np.maximum(expense - stressed * invested, 0.).sum(axis=1))
    return {'envelope_losses': ordinary_loss.tolist(), 'full_fill_net_returns': per_order.sum(axis=1).tolist(),
            'max_ordinary_loss': float(ordinary_loss.max()), 'mean_full_fill_net_return': float(per_order.sum(axis=1).mean()),
            'simulated_group_shock_worst_loss': np.max(shocked_losses, axis=0).tolist()}


def study(date, book, calendar, workspace):
    receipt, values, mark, costs, caps, forward_support = book_inputs(date, book, calendar, workspace)
    past = values[:253]
    blocks = past[21::21] / past[:-21:21] - 1.
    daily = np.diff(np.log(past[:169]), axis=0)
    correlation = np.corrcoef(daily, rowvar=False)
    assert np.isfinite(correlation).all()
    distance = np.clip(1 - correlation, 0, 2)
    distance = (distance + distance.T) / 2
    np.fill_diagonal(distance, 0.)
    groups = cut_tree(linkage(squareform(distance), method='average'), n_clusters=5).ravel()
    placebo = np.random.default_rng(44691).permutation(groups)
    assert sorted(placebo.tolist()) == sorted(groups.tolist())
    uniform = np.floor(.75 * caps).astype(int)
    arms, solver = {}, {}
    for name, labels in {'ungrouped': None, 'learned': groups, 'placebo': placebo}.items():
        quantity, info = solve(mark, costs, caps, uniform, [blocks[:4], blocks[4:8]], labels)
        solver[name] = info
        if quantity is not None:
            arms[name] = quantity
    necessary = np.any(np.array([uniform, *arms.values()]) > 0, axis=0)
    actual_ret = values[-1, necessary] / values[252, necessary] - 1. if forward_support[necessary].all() else None
    rows = {}
    for name, q in {'uniform': uniform, **arms}.items():
        invested = mark * q
        ordinary = test_stats(blocks[8:], q, mark, costs, groups)
        forward = None if actual_ret is None else test_stats(actual_ret[None, :], q[necessary], mark[necessary], costs[necessary], groups[necessary])
        rows[name] = {'marked_NAV_fraction': float(invested.sum()), 'max_cash_needed_NAV': float(q @ (mark + costs)),
                      'orders': int(np.count_nonzero(q)), 'HHI': float(((invested / invested.sum())**2).sum()),
                      'learned_group_notional_shares': [float(invested[groups == i].sum() / invested.sum()) for i in range(5)],
                      'heldout': ordinary, 'forward': forward}
    return {'date': date, **receipt, 'sizes': np.bincount(groups).tolist(), 'forward_required': int(necessary.sum()),
            'forward_available': int((necessary & forward_support).sum()), 'solver': solver, 'results': rows}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workspace', type=Path, required=True)
    p.add_argument('--check', action='store_true')
    args = p.parse_args()
    protocol = json.loads(PROTOCOL.read_text())
    inputs = args.workspace / 'hyp_execution/inputs'
    archive = args.workspace / 'archive_root/.research_work/long_history'
    calendar = pd.read_csv(inputs/'calendar.csv', parse_dates=['date']).set_index('date')
    result = {'code_sha256': sha(Path(__file__)), 'protocol_sha256': sha(PROTOCOL),
              'input_hashes': {name: sha(inputs / name) for name in (
                  'calendar.csv', 'admissions.parquet', 'windows.parquet', 'marks.parquet')},
              'market_archive_hash': sha(archive / 'prices/johnbrick_prices.parquet'),
              'halt_flags_hash': sha(archive / 'universe/source/johnbrick_no_trade_days.csv'),
              'anchors': [study(*anchor, calendar, args.workspace) for anchor in protocol['anchors']]}
    dest = HERE / 'h41_result.json'
    if args.check:
        assert result == json.loads(dest.read_text())
    else:
        dest.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    for row in result['anchors']:
        print(row['date'], row['sizes'], row['forward_available'], row['forward_required'], row['solver'])
        for name, metrics in row['results'].items():
            print(name, metrics['heldout']['max_ordinary_loss'], metrics['heldout']['mean_full_fill_net_return'],
                  max(metrics['heldout']['simulated_group_shock_worst_loss']),
                  metrics['forward']['max_ordinary_loss'] if metrics['forward'] else None)


if __name__ == '__main__':
    main()
