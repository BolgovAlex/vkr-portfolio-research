"""Evaluate H39 standardized 21-session portfolio loss thresholds."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from hashlib import file_digest, sha256
import json
from pathlib import Path
from statistics import NormalDist

import exchange_calendars as xcals
import numpy as np
import pandas as pd
from scipy.stats import t


HERE = Path(__file__).resolve().parent
TAU = .95
NORMAL = NormalDist().inv_cdf(TAU)
T5 = float(t.ppf(TAU, df=5) * np.sqrt(3 / 5))
CONTROL = 'matched_gaussian'
CANDIDATE = 'filtered_history'


def load_json(path, expected=None):
    raw = path.read_bytes()
    if expected is not None:
        assert sha256(raw).hexdigest() == expected, path
    return json.loads(raw)


def checked_inputs(root, specification):
    paths = [root / name for name in specification]
    for path, digest in zip(paths, specification.values(), strict=True):
        with path.open('rb') as stream:
            assert file_digest(stream, 'sha256').hexdigest() == digest, path
    return paths


def history_conflict(mappings, ticker, key, start, finish):
    dates, ids = mappings[ticker]
    left, right = bisect_left(dates, start), bisect_right(dates, finish)
    return any(other != key for other in ids[left:right])


def direction_panel(root, parent, scored):
    spec = parent['windows']
    raw_prices, roster_file = checked_inputs(root, parent['inputs'])
    first = pd.Timestamp(spec['query_start'])
    last = pd.Timestamp(spec['last_available'])
    filters = [('date', '>=', first), ('date', '<=', last)]
    raw = pd.read_parquet(raw_prices, columns=['date', 'ticker', 'adj_close'], filters=filters)
    calendar = xcals.get_calendar(spec['calendar'], start=first, end=last).sessions.tz_localize(None)
    levels = raw.pivot(index='date', columns='ticker', values='adj_close').reindex(calendar)
    records = pd.read_parquet(roster_file, filters=[('signal_date', '>=', first), ('signal_date', '<=', last)])
    records = records.loc[records.membership_cohort.eq('SPY')]
    identity_clocks = ['membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc']
    assert all(records[name].le(records.signal_at_utc).all() for name in identity_clocks)
    per_date = dict(tuple(records.groupby('signal_date', sort=True)))
    mappings = {ticker: (group.signal_date.tolist(), group.security_id.tolist())
                for ticker, group in records.sort_values('signal_date').groupby('provider_ticker')}
    warmup = spec['lookback_sessions']
    horizon = spec['horizon_sessions']
    weights = .94 ** np.arange(warmup - 1, -1, -1)
    weights /= weights.sum()
    outcomes = []
    for evidence in scored:
        signal = pd.Timestamp(evidence['date'])
        location = calendar.get_loc(signal)
        origin = calendar[location - warmup]
        finish = calendar[location + horizon]
        cohort = per_date[signal]
        cohort = cohort.loc[cohort.provider_ticker.isin(levels.columns)].sort_values('security_id')
        cohort = cohort.drop_duplicates('provider_ticker', keep=False)
        admissible = [not history_conflict(mappings, ticker, key, origin, signal)
                      for ticker, key in zip(cohort.provider_ticker, cohort.security_id, strict=True)]
        cohort = cohort.loc[admissible]
        history = levels.iloc[location - warmup:location + 1][cohort.provider_ticker]
        complete = np.isfinite(history).all() & history.gt(0).all()
        tickers = complete[complete].index[:spec['basket_size']]
        assert len(tickers) == spec['basket_size']
        assert sha256('\n'.join(tickers).encode()).hexdigest() == evidence['basket_sha256']
        ids = cohort.set_index('provider_ticker').security_id
        assert not any(history_conflict(mappings, ticker, ids[ticker], signal, finish) for ticker in tickers)
        x = history[tickers].to_numpy()
        train = (x[1:] / x[:-1] - 1).mean(axis=1)
        variance = float(weights @ (train ** 2))
        assert abs(variance - evidence['forecasts']['directional_ewma']) <= 1e-13
        future = levels.iloc[location:location + horizon + 1][tickers].to_numpy()
        assert len(future) == horizon + 1 and np.isfinite(future).all() and (future > 0).all()
        future_returns = (future[1:] / future[:-1] - 1).mean(axis=1)
        assert abs(float((future_returns ** 2).mean()) - evidence['realized_second_moment']) <= 1e-13
        factor = float(np.sqrt(horizon * variance))
        loss = -float(np.log1p(future_returns).sum())
        outcomes.append({'date': evidence['date'], 'end_date': str(finish.date()),
                         'adjusted_log_loss': loss, 'scale': factor, 'standardized_log_loss': loss / factor,
                         'basket_sha256': evidence['basket_sha256']})
    return outcomes


def score(realized, forecast):
    difference = realized - forecast
    return max(TAU * difference, (TAU - 1) * difference)


def predict(outcomes):
    rows = []
    for trial in outcomes:
        cutoff = trial['date']
        matured = [row for row in outcomes if row['end_date'] < cutoff]
        if len(matured) < 60:
            continue
        assert all(row['date'] < row['end_date'] < cutoff for row in matured)
        y = np.array([row['standardized_log_loss'] for row in matured])
        shape = {CANDIDATE: np.quantile(y, TAU, method='linear'),
                 CONTROL: y.mean() + NORMAL * np.std(y, ddof=1),
                 'zero_gaussian': NORMAL,
                 'zero_variance_matched_t5': T5}
        pred = {name: float(target * trial['scale']) for name, target in shape.items()}
        losses = {name: score(trial['adjusted_log_loss'], forecast) for name, forecast in pred.items()}
        exceptions = {name: int(trial['adjusted_log_loss'] > forecast) for name, forecast in pred.items()}
        rows.append({**trial, 'training_dates': len(y), 'last_matured_end_date': matured[-1]['end_date'],
                     'thresholds': pred, 'pinball_losses': losses, 'exceptions': exceptions})
    return rows


def summarize(rows):
    keys = list(rows[0]['thresholds'])
    loss = {name: float(np.mean([row['pinball_losses'][name] for row in rows])) for name in keys}
    exceed = {name: sum(row['exceptions'][name] for row in rows) for name in keys}
    return {'dates': len(rows), 'pinball_means': loss, 'exception_counts': exceed,
            'relative_qloss_gain_vs_matched': 1 - loss[CANDIDATE] / loss[CONTROL]}


def uncertainty(rows, finish):
    months = pd.period_range(rows[0]['date'], finish, freq='M')
    grid = np.full(len(months), np.nan)
    for row in rows:
        index = months.get_loc(pd.Period(row['date'], freq='M'))
        assert np.isnan(grid[index])
        grid[index] = row['pinball_losses'][CANDIDATE] - row['pinball_losses'][CONTROL]
    rng = np.random.default_rng(3901)
    width = 6
    starts = rng.integers(0, len(grid), (8000, (len(grid) + width - 1) // width, 1))
    taken = ((starts + np.arange(width)) % len(grid)).reshape(8000, -1)[:, :len(grid)]
    selected = grid[taken]
    assert np.isfinite(selected).any(axis=1).all()
    return {'calendar_months': len(months), 'missing_or_right_edge_dates': int(np.isnan(grid).sum()),
            'block_95pct_descriptive': np.quantile(np.nanmean(selected, axis=1), [.025, .975]).tolist()}


def run(root, h37, protocol):
    locked = protocol['locked_h37_artifacts']
    parent = load_json(h37 / 'protocol.json', locked['protocol.json'])
    previous = load_json(h37 / 'result.json', locked['result.json'])
    accepted = [row for row in previous['months'] if row['status'] == 'scored']
    assert len(accepted) == 178
    observed = direction_panel(root, parent, accepted)
    rows = predict(observed)
    cut = parent['windows']['split']
    result = {'all': summarize(rows),
              'early': summarize([row for row in rows if row['date'] < cut]),
              'late': summarize([row for row in rows if row['date'] >= cut])}
    years = sorted(set(row['date'][:4] for row in rows))
    omit = {year: summarize([row for row in rows if not row['date'].startswith(year)])[
        'relative_qloss_gain_vs_matched'] for year in years}
    provisional = (result['all']['relative_qloss_gain_vs_matched'] >= .05
                   and all(result[k]['dates'] >= 20 and result[k]['relative_qloss_gain_vs_matched'] >= 0
                           for k in ('early', 'late')) and min(omit.values()) > 0)
    return {'protocol': protocol['id'], 'protocol_sha256': sha256((HERE / 'protocol.json').read_bytes()).hexdigest(),
            'source_sha256': sha256(Path(__file__).read_bytes()).hexdigest(), 'parent_observed_dates': len(observed),
            'summaries': result, 'leave_one_year_out_relative_gain': omit, 'provisional_advance': provisional,
            'paired_uncertainty': uncertainty(rows, parent['windows']['last_available']), 'rows': rows}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--h37-folder', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run(args.root, args.h37_folder, load_json(HERE / 'protocol.json'))
    output = HERE / 'result.json'
    if args.check:
        assert json.loads(output.read_text()) == result
    else:
        output.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(json.dumps({k: v for k, v in result.items() if k != 'rows'}))


if __name__ == '__main__':
    main()
