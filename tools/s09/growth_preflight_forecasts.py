"""Run two causal-clock forecast diagnostics on development archives."""

from argparse import ArgumentParser
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit

from tools.s09.m07_development import read_archive
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/algorithm_growth/preflight/forecasts'
PROTOCOL = OUT / 'protocol.json'
ADMISSION = ROOT / 'research/data_foundation/s02/admissions.parquet'
BARS = ROOT / 'research/data_foundation/s02_daily/development_warmup_closes.parquet'
WINDOWS = ROOT / 'research/data_foundation/s02_daily/development_signal_windows.parquet'
DAILY_MANIFEST = ROOT / 'research/data_foundation/s02_daily/manifest.json'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
R2 = ROOT / 'research/completion/m03_s01_monthly_replay_r2/gamma_3.json.gz'
WIDE = ROOT / 'research/completion/m03_wide_development/year_end.json.gz'
FLOOR = 1e-10
RIDGE = 10.


def load_schedules():
    clocks = pd.read_csv(CALENDAR, usecols=['date', 'daily_bar_available_at_utc', 'signal_at_utc'],
                         dtype={'date': str}).set_index('date', verify_integrity=True).loc['2016':'2021-02']
    assert clocks.index.is_monotonic_increasing
    clocks = clocks.apply(lambda s: pd.to_datetime(s, format='mixed', utc=True))
    admissions = pd.read_parquet(ADMISSION, columns=['signal_date', 'security_id', 'provider_ticker',
                                'admission_pass', 'ticker_known_at_utc', 'cusip_known_at_utc'],
                                filters=[('signal_date', '>=', pd.Timestamp('2017-03-01')),
                                         ('signal_date', '<=', pd.Timestamp('2021-01-31'))])
    admissions['signal_date'] = pd.to_datetime(admissions.signal_date).dt.strftime('%Y-%m-%d')
    for col in ('ticker_known_at_utc', 'cusip_known_at_utc'):
        admissions[col] = pd.to_datetime(admissions[col], format='mixed', utc=True)
    by_date = {str(day): group.set_index('security_id', verify_integrity=True)
               for day, group in admissions.groupby('signal_date', sort=True)}
    for day, mapping in by_date.items():
        decision = clocks.at[day, 'signal_at_utc']
        known = mapping.admission_pass.notna()
        assert mapping.loc[known, 'ticker_known_at_utc'].le(decision).all()
        assert mapping.loc[known, 'cusip_known_at_utc'].le(decision).all()
    warmup = pd.read_parquet(WINDOWS, filters=[('signal_date', '>=', pd.Timestamp('2017-03-01')),
                                               ('signal_date', '<=', pd.Timestamp('2020-11-30'))])
    warmup['signal_date'] = warmup.signal_date.dt.strftime('%Y-%m-%d')
    warmup['first_session'] = warmup.first_session.dt.strftime('%Y-%m-%d')
    warmup_by_date = {str(day): group.set_index('security_id', verify_integrity=True)
                      for day, group in warmup.groupby('signal_date', sort=True)}
    return clocks, by_date, warmup_by_date


def load_bars():
    data = pd.read_parquet(BARS, columns=['session_date', 'provider_ticker', 'adjusted_close_archive',
                                        'assumed_available_at_utc', 'source'],
                           filters=[('session_date', '>=', pd.Timestamp('2016-11-01')),
                                    ('session_date', '<=', pd.Timestamp('2020-12-31'))])
    data['session_date'] = pd.to_datetime(data.session_date).dt.strftime('%Y-%m-%d')
    stamps = pd.to_datetime(data.assumed_available_at_utc, format='mixed', utc=True)
    assert np.isfinite(data.adjusted_close_archive).all() and (data.adjusted_close_archive > 0).all()
    data['available_ns'] = stamps.astype('int64')
    levels = data.pivot(index='session_date', columns='provider_ticker', values='adjusted_close_archive')
    available = data.pivot(index='session_date', columns='provider_ticker', values='available_ns')
    sources = data.pivot(index='session_date', columns='provider_ticker', values='source')
    return levels, available, sources


def design(history, direction):
    projected = history @ direction
    weights = .94 ** np.arange(len(history) - 1, -1, -1)
    weights /= weights.sum()
    ewma = max(FLOOR, float(weights @ (projected ** 2)))
    simple = max(FLOOR, float(np.mean(projected ** 2)))
    diagonal = max(FLOOR, float(weights @ ((history ** 2) @ (direction ** 2))))
    features = [np.log(ewma), np.log(simple / ewma), np.log(diagonal / ewma),
                (direction ** 2).sum(), abs(direction.sum())]
    return features, ewma, diagonal


def direction_data(clocks, by_date, warmup_by_date, paths):
    levels, availability, sources = load_bars()
    result = []
    for book, case in paths.items():
        for signal, submitted in case['orders_common']:
            row = {'book': book, 'signal': signal}
            result.append(row)
            if not submitted:
                row['status'] = 'no_orders'
                continue
            signal_at = clocks.at[signal, 'signal_at_utc']
            idx = clocks.index.get_loc(signal)
            stamp = signal_at.value
            past_dates = clocks.index[idx - 63:idx + 1]
            mark_dates = clocks.index[idx:idx + 22]
            assert len(past_dates) == 64 and len(mark_dates) == 22 and mark_dates[-1] <= '2020-12-31'
            roster = by_date[signal]
            vector = pd.Series({key: float(Decimal(shares) * Decimal(limit)) for key, shares, limit in submitted})
            gross = vector.abs().sum()
            assert len(vector) == len(submitted) and gross > 0
            eligible = roster.loc[roster.admission_pass.notna(), 'provider_ticker'].reindex(vector.index).dropna()
            assert eligible.is_unique
            history_range = warmup_by_date[signal].reindex(eligible.index)
            eligible = eligible.loc[eligible.eq(history_range.provider_ticker)
                                    & history_range.first_session.le(past_dates[0])]
            prices = levels.reindex(index=past_dates, columns=eligible.tolist())
            bar_times = availability.reindex(index=past_dates, columns=eligible.tolist())
            history_source = sources.reindex(index=past_dates, columns=eligible.tolist())
            support = prices.notna().all() & bar_times.le(stamp).all() & history_source.nunique().eq(1)
            eligible = eligible.loc[support.to_numpy()]
            volume = vector.loc[eligible.index].abs().sum()
            row.update(order_count=len(vector), retained_count=len(eligible),
                       retained_notional_fraction=float(volume / gross))
            if volume / gross < .8:
                row['status'] = 'insufficient_asof_direction_support'
                continue
            direction = vector.loc[eligible.index].to_numpy() / volume
            values = prices.loc[:, eligible.tolist()].to_numpy()
            features, ewma, diagonal = design(values[1:] / values[:-1] - 1, direction)
            row.update(ewma=ewma, diagonal=diagonal, features=list(map(float, features)))
            witness = next(day for day in by_date if day >= mark_dates[-1])
            witness_at = clocks.at[witness, 'signal_at_utc']
            verified = by_date[witness].reindex(eligible.index)
            complete_id = (eligible.eq(verified.provider_ticker) & verified.ticker_known_at_utc.le(witness_at)
                           & verified.cusip_known_at_utc.le(witness_at)).all()
            if not complete_id:
                row['status'] = 'unverified_future_issue_identity'
                continue
            future = levels.reindex(index=mark_dates, columns=eligible.tolist())
            clocks_future = availability.reindex(index=mark_dates, columns=eligible.tolist())
            archived_source = sources.reindex(index=past_dates.union(mark_dates), columns=eligible.tolist())
            if (future.isna().any().any() or clocks_future.isna().any().any()
                    or not archived_source.nunique().eq(1).all()):
                row['status'] = 'unobserved_future_adjusted_marks'
                continue
            realized = future.to_numpy()
            realized_direction = (realized[1:] / realized[:-1] - 1) @ direction
            row.update(status='marked', mark_end=mark_dates[-1], identity_witness=witness,
                       mature_at=max(pd.Timestamp(int(clocks_future.to_numpy().max()), tz='UTC'),
                                     witness_at).isoformat(),
                       y=max(FLOOR, float(np.mean(realized_direction ** 2))))
    return result


def standardize(train, pred):
    average = train.mean(axis=0)
    spread = train.std(axis=0)
    spread[spread < 1e-12] = 1.
    return (train - average) / spread, (pred - average) / spread


def predict_variance(train, row):
    x = np.array([sample['features'] for sample in train])
    y = np.log([sample['y'] for sample in train])
    x, test = standardize(x, np.array(row['features']))
    coeff = np.linalg.solve(x.T @ x + RIDGE * np.eye(x.shape[1]), x.T @ (y - y.mean()))
    intercept = y.mean()
    correction = np.exp(y - (x @ coeff + intercept)).mean()
    return max(FLOOR, float(np.exp(test @ coeff + intercept) * correction))


def qlike(y, prediction):
    ratio = y / prediction
    return float(ratio - np.log(ratio) - 1)


def score_direction(rows, clocks):
    marked = [row for row in rows if row['status'] == 'marked']
    for row in marked:
        decision = clocks.at[row['signal'], 'signal_at_utc']
        train = [sample for sample in marked if pd.Timestamp(sample['mature_at']) < decision]
        row['causal_training_dates'] = len(train)
        if len(train) >= 12:
            assert all(sample['signal'] < row['signal'] for sample in train)
            row['ridge'] = predict_variance(train, row)
            row['loss'] = {method: qlike(row['y'], row[method]) for method in ('ewma', 'diagonal', 'ridge')}
    scored = [row for row in marked if 'loss' in row]
    compare = np.array([row['loss']['ridge'] - row['loss']['ewma'] for row in scored])
    interval = None
    if len(compare) >= 12:
        rng = np.random.default_rng(711)
        blocks = np.ceil(len(compare) / 6).astype(int)
        starts = rng.integers(len(compare), size=(10000, blocks, 1))
        indices = ((starts + np.arange(6)) % len(compare)).reshape(10000, -1)[:, :len(compare)]
        interval = np.quantile(compare[indices].mean(axis=1), [.025, .975]).tolist()
    means = {}
    for book in ('all', *dict.fromkeys(row['book'] for row in rows)):
        active = [row for row in scored if book == 'all' or row['book'] == book]
        means[book] = {'dates': len(active), 'wins_ridge_vs_ewma': int(sum(row['loss']['ridge'] < row['loss']['ewma']
                                                                        for row in active)),
                       'avg_qlike': {m: float(np.mean([row['loss'][m] for row in active])) if active else None
                                     for m in ('ewma', 'diagonal', 'ridge')}}
    return {'rows': rows, 'status_counts': {str(k): int(v) for k, v in pd.Series([r['status'] for r in rows]).value_counts().items()},
            'means': means, 'ridge_minus_ewma_circular_95pct_descriptive': interval}


def fill_batches(clocks, by_date, case):
    fills = {(day, key): (Decimal(quantity), Decimal(price)) for day, key, quantity, price, _ in case['fills_common']}
    assert len(fills) == len(case['fills_common'])
    matched = set()
    batches = {}
    for signal, requests in case['orders_common']:
        day = case['decisions'][signal]['after_trade']['execution_session']
        assert day == clocks.index[clocks.index.get_loc(signal) + 1]
        nav = Decimal(case['decisions'][signal]['signal_nav_usd'])
        roster = by_date[signal]
        admitted = set(roster.index[roster.admission_pass.notna()])
        assert len({request[0] for request in requests}) == len(requests)
        batch = []
        for key, submitted, price_limit in requests:
            quantity = Decimal(submitted)
            limit = Decimal(price_limit)
            assert quantity == quantity.to_integral_value() and quantity != 0 and limit > 0
            actual, price = fills.get((day, key), (Decimal(0), Decimal(0)))
            assert actual == actual.to_integral_value()
            assert 0 <= actual / quantity <= 1
            if actual:
                assert (price - limit) * actual <= 0
                matched.add((day, key))
            batch.append({'sell': int(quantity < 0), 'notional': float(abs(quantity) * limit / nav),
                          'out_of_roster': int(key not in admitted), 'refused': int(actual == 0),
                          'partial': int(actual != 0 and actual != quantity)})
        batches[signal] = {'event_release': clocks.at[day, 'daily_bar_available_at_utc'],
                           'rows': batch, 'execution': day}
    assert matched == fills.keys()
    assert sum(row['refused'] for b in batches.values() for row in b['rows']) == sum(
        case['execution_refusals_full_trace'].values())
    return batches


def fill_features(rows):
    return np.array([[r['sell'], np.log(r['notional']), r['out_of_roster']] for r in rows])


def logistic(train, test):
    x, xp = standardize(fill_features(train), fill_features(test))
    x = np.column_stack((np.ones(len(x)), x))
    xp = np.column_stack((np.ones(len(xp)), xp))
    target = np.array([r['refused'] for r in train])

    def objective(w):
        fit = x @ w
        loss = np.sum(np.logaddexp(0, fit) - target * fit) + RIDGE * (w[1:] @ w[1:]) / 2
        gradient = x.T @ (expit(fit) - target)
        gradient[1:] += RIDGE * w[1:]
        return float(loss), gradient

    opt = minimize(objective, np.zeros(x.shape[1]), jac=True, method='BFGS', options={'gtol': 1e-7})
    assert np.max(np.abs(opt.jac)) < 2e-6, opt.message
    return expit(xp @ opt.x)


def refusal_scores(clocks, batches, case):
    table = []
    for signal, b in batches.items():
        prior = [e for e in batches.values() if e['event_release'] < clocks.at[signal, 'signal_at_utc']]
        assert all(e['execution'] < signal for e in prior)
        train = [r for e in prior for r in e['rows']]
        test = b['rows']
        events = sum(r['refused'] for r in train)
        row = {'signal': signal, 'execution': b['execution'], 'orders': len(test), 'no_fill': sum(r['refused'] for r in test),
               'partial': sum(r['partial'] for r in test), 'prior_batches': len(prior), 'prior_no_fill': events}
        table.append(row)
        if not test or len(prior) < 4 or min(events, len(train) - events) < 2:
            continue
        baseline = {}
        for side in (0, 1):
            side_rows = [r for r in train if r['sell'] == side]
            baseline[side] = (1 + sum(r['refused'] for r in side_rows)) / (2 + len(side_rows))
        options = {'side_rate_beta': np.array([baseline[r['sell']] for r in test]),
                   'logistic': logistic(train, test)}
        y = np.array([r['refused'] for r in test])
        row['loss'] = {key: {'brier': float(np.mean((y - p) ** 2)),
                            'log_loss': float(-np.mean(y * np.log(p) + (1 - y) * np.log1p(-p)))}
                       for key, p in options.items()}
    scored = [row['loss'] for row in table if 'loss' in row]
    measures = {name: {metric: float(np.mean([row[name][metric] for row in scored])) if scored else None
                       for metric in ('brier', 'log_loss')} for name in ('side_rate_beta', 'logistic')}
    return {'rows': table, 'archive_refusal_reasons': case['execution_refusals_full_trace'], 'evaluation_dates': len(scored),
            'orders': sum(x['orders'] for x in table), 'partial': sum(x['partial'] for x in table),
            'not_filled': sum(x['no_fill'] for x in table), 'mean_by_date': measures}


def run():
    daily = load_json(DAILY_MANIFEST)
    assert all(file_info(path) in daily['outputs'] for path in (BARS, WINDOWS))
    assert file_info(ADMISSION) in daily['inputs']
    clocks, by_date, warmup_by_date = load_schedules()
    old = read_archive(R2)['rerun']['methods']
    wide = read_archive(WIDE)['pvh_cases']['2020-03-19']['methods']
    directional = direction_data(clocks, by_date, warmup_by_date, {'S01_2017_2019': old['kelly'], 'S09_2020': wide['kelly']})
    refused = fill_batches(clocks, by_date, wide['equal'])
    return {'protocol': load_json(PROTOCOL)['id'], 'directional_variance': score_direction(directional, clocks),
            'conditional_refusal': refusal_scores(clocks, refused, wide['equal']),
            'inputs': [file_info(path) for path in (PROTOCOL, Path(__file__), CALENDAR, ADMISSION, BARS, WINDOWS, DAILY_MANIFEST, R2, WIDE)]}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    outcome = run()
    target = OUT / 'result.json'
    if args.check:
        assert load_json(target) == outcome
    else:
        save_json(target, outcome)
    for key, value in outcome['directional_variance']['means'].items():
        print(key, value)
    print('refusal', {k: v for k, v in outcome['conditional_refusal'].items() if k != 'rows'})


if __name__ == '__main__':
    main()
