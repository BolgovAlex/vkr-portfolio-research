"""Recalculate S05 v1 timing, artifact provenance and metrics without model fits."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[2]
RESEARCH = ROOT / 'research/studies/model_v1'
KEYS = ['security_id', 'source_symbol', 'signal_date']
LANES = {
    'base': ['historical', 'momentum', 'ridge_raw', 'ridge_market', 'hgb_raw'],
    'ranking': ['rank_ridge', 'rank_hgb'],
    'neural': ['mlp_primary', 'mlp_adam'],
    'stacking': ['mean3', 'stack3', 'mean4', 'stack4'],
}
ORDER_ONLY = {'momentum', 'rank_ridge', 'rank_hgb'}


def read_json(path):
    return json.loads(path.read_text(encoding='utf8'))


def hash_file(path):
    return sha256(path.read_bytes()).hexdigest()


def digest(frame):
    rows = sorted(frame[KEYS].itertuples(name=None, index=False))
    keys = pd.DataFrame(rows, columns=KEYS)
    return sha256(keys.to_csv(index=False, lineterminator='\n').encode()).hexdigest()


def normalize(frame, state):
    array = frame[state['predictors']].to_numpy()
    filled = np.copy(array)
    bad_rows, bad_cols = np.where(np.isnan(filled))
    filled[bad_rows, bad_cols] = np.asarray(state['median'])[bad_cols]
    transformed = np.minimum(np.maximum(filled, state['clip_low']), state['clip_high'])
    return (transformed - state['center']) / state['scale']


def neural_prediction(path, data, checkpoint):
    with np.load(path, allow_pickle=False) as archive:
        theta = archive[checkpoint]
        center, scale = float(archive['target_mean']), float(archive['target_scale'])
    n_features = data.shape[1]
    hidden = (len(theta) - 1) // (n_features + 2)
    index = n_features * hidden
    first = theta[:index].reshape(n_features, hidden)
    bias = theta[index:index + hidden]
    second = theta[index + hidden:-1]
    return (np.tanh(data @ first + bias) @ second + theta[-1]) * scale + center


class Review:
    def __init__(self, run_paths):
        self.paths = run_paths
        self.counts = {}
        self.errors = []
        self.metrics = {}
        self.monthly = {}
        self.max_replay_error = {}
        self.freeze = read_json(RESEARCH / 'prefit_freeze.json')
        self.protocol = read_json(RESEARCH / 'protocol.json')
        self.features = pd.read_parquet(ROOT / self.protocol['inputs'][1])
        labels = pd.read_parquet(ROOT / self.protocol['inputs'][2])
        calendar = pd.read_csv(ROOT / self.protocol['inputs'][4], dtype=str)
        self.target = self.protocol['target']
        self.panel = self.features[KEYS].merge(labels, on=KEYS, validate='one_to_one')
        self.panel = self.panel.merge(calendar[['session_date', 'monthly_signal_at_utc']],
                                      left_on='signal_date', right_on='session_date', validate='many_to_one')
        self.year = self.panel.signal_date.str[:4].astype(int)
        self.signal = pd.to_datetime(self.panel.monthly_signal_at_utc, format='mixed', utc=True)
        self.end = pd.to_datetime(self.panel.label_end_date, format='mixed', utc=True)
        self.available = pd.to_datetime(self.panel.label_available_at_utc, format='mixed', utc=True)
        self.fit = {
            int(row.month[:4]): pd.Timestamp(row.session_date + 'T' + self.protocol['calendar']['fit_time_utc'], tz='UTC')
            for row in calendar.itertuples() if row.month.endswith('-01')
        }
        self.lane_frames = {}

    def require(self, group, condition, detail):
        self.counts[group] = self.counts.get(group, 0) + 1
        if not bool(condition):
            self.errors.append(f'{group}: {detail}')

    def train(self, boundary):
        return self.panel.loc[(self.signal < boundary) & (self.end < boundary) &
                              (self.available < boundary) & self.panel.label_observed]

    def release_checks(self):
        ck = self.require
        ck('freeze', self.freeze['fits_before_freeze'] == 0, 'nonzero prefreeze fit count')
        ck('freeze', self.freeze['protocol_sha256'] == hash_file(RESEARCH / 'protocol.json'), 'protocol digest')
        for group in ('core_code', 'inputs'):
            for name, expected in self.freeze[group].items():
                ck('freeze', hash_file(ROOT / name) == expected, name)
        ck('release', len(self.features) == len(self.panel) == 60891, 'feature, label and signal join count')
        ck('release', self.panel.label_observed.eq(self.panel[self.target].notna()).all(), 'observed-label flag')
        for fold in self.freeze['folds']:
            year = fold['year']
            boundary = self.fit[year]
            train = self.train(boundary)
            current = self.panel.loc[self.year.eq(year)]
            ck('causality', pd.Timestamp(fold['base_fit_at_utc']) == boundary, f'{year} fit clock')
            ck('causality', self.signal.loc[current.index].gt(boundary).all(), f'{year} fit before all forecast signals')
            ck('causality', pd.Timestamp(fold['train_label_available_max_at_utc']) == self.available.loc[train.index].max(),
               f'{year} max label availability')
            ck('causality', pd.Timestamp(fold['train_label_end_max_date'], tz='UTC') == self.end.loc[train.index].max(),
               f'{year} max label end')
            ck('causality', set(train.signal_date).isdisjoint(current.signal_date), f'{year} disjoint grouped dates')
            ck('causality', fold['training_key_sha256'] == digest(train), f'{year} completed label mask')
            ck('causality', fold['forecast_key_sha256'] == digest(current), f'{year} all eligible forecast rows')

    def lane_checks(self, lane, path):
        ck = self.require
        manifest = read_json(path / 'run.json')
        ck(lane, manifest['status'] in {'complete', 'completed'}, 'run complete')
        ck(lane, pd.Timestamp(manifest['started_at']) >= pd.Timestamp(self.freeze['frozen_at_utc']), 'started after freeze')
        ck(lane, manifest['protocol_sha256'] == self.freeze['protocol_sha256'], 'protocol digest')
        ck(lane, manifest['input_hashes'] == self.freeze['inputs'], 'input digest')
        for name, value in manifest['code_hashes'].items():
            file = RESEARCH.parents[1] / 'tools/model_v1' / name
            if str(file.relative_to(ROOT)).replace(chr(92), '/') in self.freeze['core_code']:
                ck(lane, hash_file(file) == value, f'code digest {name}')
        for output in manifest['outputs']:
            ck(lane, hash_file(path / output['path']) == output['sha256'], f"output {output['path']}")
        budget = self.protocol['budget'][{'base':'base_fits', 'ranking':'rank_fits', 'neural':'neural_objectives',
                                         'stacking':'meta_fits'}[lane]]
        log = [json.loads(line) for line in (path / 'fit_attempts.jsonl').read_text(encoding='utf8').splitlines()]
        ck(lane, len(log) == 2 * budget, 'attempt log length')
        ck(lane, all(row['status'] == 'started' for row in log[::2]), 'every attempt start')
        ck(lane, all(row['status'] in {'complete', 'completed'} for row in log[1::2]), 'every attempt completion')
        pred = pd.read_parquet(path / 'predictions.parquet')
        first = self.protocol['calendar']['oof_start' if lane in {'base','neural'} else 'eval_start']
        expected = self.panel.loc[self.year.between(first, self.protocol['calendar']['end'])]
        ck(lane, len(pred) == len(expected) and digest(pred) == digest(expected), 'exact forecast frame keys')
        ck(lane, np.isfinite(pred[LANES[lane]].to_numpy()).all(), 'finite predictions')
        ck(lane, self.target not in pred.columns and 'y' not in pred.columns, 'forecast artifact excludes labels')
        for year, rows in pred.groupby(pred.signal_date.str[:4].astype(int)):
            col = 'meta_fit_at_utc' if lane == 'stacking' else 'base_fit_at_utc'
            ck(lane, pd.to_datetime(rows[col], utc=True).eq(self.fit[year]).all(), f'{year} forecast fit timestamps')
        self.lane_frames[lane] = pred
        return log[1::2]

    def compute_metrics(self):
        start = self.protocol['calendar']['eval_start']
        obs = self.panel.loc[self.year.ge(start), KEYS + [self.target, 'label_observed']]
        absent = obs.loc[~obs.label_observed]
        self.require('evaluation', len(absent) == 464, '464 missing outcomes in forecast grid')
        self.require('evaluation', absent.signal_date.eq('2021-12-31').sum() == 461, '461 retained final-month keys')
        for lane, pred in self.lane_frames.items():
            eval_rows = obs.merge(pred[KEYS + LANES[lane]], on=KEYS, validate='one_to_one')
            labeled = eval_rows[eval_rows.label_observed]
            self.require('evaluation', len(labeled) == 37919, f'{lane} common observed rows')
            self.require('evaluation', labeled.signal_date.nunique() == 95, f'{lane} common observed months')
            for method in LANES[lane]:
                month_spearman, month_mse = {}, {}
                for date, rows in labeled.groupby('signal_date'):
                    if rows[method].nunique() > 1 and rows[self.target].nunique() > 1:
                        month_spearman[date] = float(spearmanr(rows[method], rows[self.target]).statistic)
                    if method not in ORDER_ONLY:
                        residual = rows[method] - rows[self.target]
                        month_mse[date] = float(np.dot(residual, residual) / len(rows))
                self.monthly[method] = {'rank_ic': month_spearman, 'mse': month_mse}
                self.metrics[method] = {
                    'rank_ic': float(np.mean(list(month_spearman.values()))) if month_spearman else None,
                    'rank_months': len(month_spearman),
                    'mse': float(np.mean(list(month_mse.values()))) if month_mse else None,
                }

    def replay(self, lane, path):
        for year in (2014, 2021):
            forecast = self.lane_frames[lane]
            forecast = forecast.loc[forecast.signal_date.str.startswith(str(year))]
            rows = forecast.merge(self.features, on=KEYS, validate='one_to_one')
            if lane == 'base':
                audit = read_json(path / f'fold_{year}.json')
                train = self.train(self.fit[year])
                history = train[train.signal_date.isin(sorted(train.signal_date.unique())[-60:])]
                fallback = np.mean([part[self.target].mean() for _, part in history.groupby('signal_date')])
                averages = history.groupby('security_id')[self.target].mean()
                for method in LANES[lane]:
                    if method == 'historical':
                        recreated = np.array([averages.get(asset, fallback) for asset in rows.security_id])
                    elif method == 'momentum':
                        recreated = rows.momentum_252.to_numpy()
                    else:
                        state = audit['preprocess_market' if method == 'ridge_market' else 'preprocess_full']
                        recreated = joblib.load(path / f'{method}_{year}.joblib').predict(normalize(rows, state))
                    self.record_replay(year, method, recreated, rows[method])
            if lane == 'ranking':
                audit = read_json(path / f'fold_{year}_audit.json')
                data = normalize(rows, audit['preprocessor'])
                for method in LANES[lane]:
                    recreated = joblib.load(path / 'models' / f'{year}_{method}.joblib').predict(data)
                    self.record_replay(year, method, recreated, rows[method])
            if lane == 'neural':
                state = read_json(path / f'{year}_outer_preprocessor.json')
                data = normalize(rows, state)
                for method, checkpoint in [('mlp_primary', 'theta'), ('mlp_adam', 'adam_theta')]:
                    recreated = neural_prediction(path / f'{year}_outer_checkpoint.npz', data, checkpoint)
                    self.record_replay(year, method, recreated, rows[method])

    def record_replay(self, year, method, recreated, recorded):
        max_error = float(np.max(np.abs(recreated - recorded.to_numpy())))
        self.max_replay_error[f'{year}_{method}'] = max_error
        self.require('replay', max_error < 1e-11, f'{year} {method} max error {max_error}')

    def run(self):
        self.release_checks()
        for lane, path in self.paths.items():
            attempts = self.lane_checks(lane, path)
            if lane == 'neural':
                self.neural_checks(path, attempts)
            if lane == 'stacking':
                self.stack_checks(path)
            self.replay(lane, path)
        self.compute_metrics()

    def neural_checks(self, path, attempts):
        ck = self.require
        count = self.protocol['neural_diagnostics']['validation_months']
        threshold = self.protocol['neural']['certificate_gradient_inf']
        for attempt in attempts:
            year, kind = attempt['year'], attempt['kind']
            outer = self.train(self.fit[year])
            if kind == 'inner':
                dates = sorted(outer.signal_date.unique())[-count:]
                validation = outer.loc[outer.signal_date.isin(dates)]
                boundary = pd.Timestamp(dates[0] + 'T' + self.protocol['calendar']['fit_time_utc'], tz='UTC')
                train = outer.loc[outer.index.intersection(self.train(boundary).index)]
                ck('neural_timing', digest(validation) == attempt['validation_key_sha256'], f'{year} inner validation')
                ck('neural_timing', set(train.signal_date).isdisjoint(validation.signal_date), f'{year} inner groups')
            else:
                train, boundary = outer, self.fit[year]
            ck('neural_timing', pd.Timestamp(attempt['fit_at_utc']) == boundary, f'{year} {kind} boundary')
            ck('neural_timing', digest(train) == attempt['training_key_sha256'], f'{year} {kind} train')
            ck('neural_timing', (attempt['gradient_inf'] <= threshold) == attempt['stationary'],
               f'{year} {kind} stationarity indicator')
        self.stationary = {kind: sum(row['stationary'] for row in attempts if row['kind'] == kind)
                           for kind in ('inner', 'outer')}

    def stack_checks(self, path):
        ck = self.require
        forecasts = self.lane_frames['base'].merge(
            self.lane_frames['neural'][KEYS + LANES['neural']], on=KEYS, validate='one_to_one')
        for item in read_json(path / 'audits.json'):
            year, library = item['year'], item['library']
            prefix = self.train(self.fit[year])
            prefix = prefix.loc[prefix.signal_date.str[:4].astype(int).lt(year)]
            meta = prefix.merge(forecasts, on=KEYS, validate='one_to_one')
            ck('stacking_timing', digest(meta) == item['training_key_sha256'], f'{year} stack{library} meta keys')
            fitted = read_json(path / item['weights_file'])
            columns = self.protocol['stacking']['libraries'][str(library)]
            ck('stacking_timing', fitted['base_columns'] == columns and set(columns).isdisjoint(ORDER_ONLY),
               f'{year} stack{library} raw return library')
            ck('stacking_timing', meta.signal_date.nunique() == item['meta_training_dates'],
               f'{year} stack{library} dates')
            ck('stacking_timing', meta.signal_date.nunique() >= self.protocol['stacking']['min_dates'],
               f'{year} stack{library} min dates')
            ck('stacking_timing', (pd.to_datetime(meta.base_fit_at_utc, utc=True)
                                  < pd.to_datetime(meta.monthly_signal_at_utc, utc=True)).all(),
               f'{year} stack{library} out-of-time base forecasts')
            current = self.lane_frames['stacking']
            current = current.loc[current.signal_date.str.startswith(str(year))].merge(forecasts, on=KEYS)
            self.record_replay(year, f'mean{library}', current[columns].to_numpy().mean(axis=1), current[f'mean{library}'])
            preds = fitted['original_intercept'] + current[columns].to_numpy() @ fitted['original_coef']
            self.record_replay(year, f'stack{library}', preds, current[f'stack{library}'])

    def compare_evaluation(self, path):
        check = self.require
        manifest = read_json(path / 'run.json')
        for item in manifest['outputs']:
            check('evaluation', hash_file(path / item['path']) == item['sha256'], f"output {item['path']}")
        for lane, item in manifest['forecast_inputs'].items():
            check('evaluation', hash_file(self.paths[lane] / 'predictions.parquet') == item['sha256'], f'input {lane}')
        summary = read_json(path / 'comparison.json')
        for key, value in dict(score_rows=38383, label_rows=37919, label_months=95, prediction_months=96).items():
            check('evaluation', summary[key] == value, f'comparison summary {key}')
        stored = pd.read_csv(path / 'metrics.csv').set_index('model')
        recorded_monthly = pd.read_csv(path / 'monthly.csv').set_index(['model', 'date'])
        for method, metrics in self.metrics.items():
            row = stored.loc[method]
            check('evaluation', row.rank_ic_months == metrics['rank_months'], f'{method} defined IC dates')
            for name in ('rank_ic', 'mse'):
                expected = metrics[name]
                agrees = pd.isna(row[name]) if expected is None else np.isclose(row[name], expected, atol=1e-13, rtol=0)
                check('evaluation', agrees, f'{method} summary {name}')
                for date, value in self.monthly[method][name].items():
                    check('monthly', np.isclose(recorded_monthly.loc[(method, date), name], value, atol=1e-13, rtol=0),
                          f'{method} {date} {name}')
            if method in ORDER_ONLY:
                fields = ['mse', 'mae', 'bias', 'r2_vs_historical', 'calibration_slope', 'calibration_intercept']
                check('units', row[fields].isna().all() and self.monthly[method]['mse'] == {}, f'{method} no return errors')
        dates = sorted(self.monthly['historical']['mse'])
        settings = self.protocol['evaluation']['bootstrap']
        block, n = settings['block_months'], len(dates)
        rng = np.random.default_rng(settings['seed'])
        draws = rng.integers(n, size=(settings['reps'], (n + block - 1) // block))
        indices = np.array([[(start + offset) % n for start in sample for offset in range(block)][:n]
                            for sample in draws])
        contrasts = pd.read_csv(path / 'contrasts.csv')
        primary = [tuple(row) for row in self.protocol['evaluation']['primary_contrasts']]
        observed = []
        for row in contrasts.itertuples(index=False):
            names = (row.metric, row.candidate, row.control)
            if row.primary:
                observed.append(names)
            first, last = (row.candidate, row.control) if row.metric == 'rank_ic' else (row.control, row.candidate)
            one, two = self.monthly[first][row.metric], self.monthly[last][row.metric]
            differences = np.array([one.get(date, np.nan) - two.get(date, np.nan) for date in dates])
            samples = np.nanmean(differences[indices], axis=1)
            samples = samples[np.isfinite(samples)]
            alpha = 1 - settings['interval']
            marginal = np.quantile(samples, [alpha / 2, 1 - alpha / 2])
            check('bootstrap', row.months == np.isfinite(differences).sum(), f'{names} matched months')
            check('bootstrap', np.allclose(marginal, [row.ci95_low, row.ci95_high], atol=1e-13, rtol=0), f'{names} marginal')
            check('bootstrap', np.isclose(np.nanmean(differences), row.effect_candidate_improvement, atol=1e-13, rtol=0),
                  f'{names} pairwise effect')
            if row.primary:
                prob = alpha / (2 * len(primary))
                family = np.quantile(samples, [prob, 1 - prob])
                check('bootstrap', np.allclose(family, [row.family_ci95_low, row.family_ci95_high], atol=1e-13, rtol=0),
                      f'{names} simultaneous')
        check('bootstrap', observed == primary, 'eight frozen primary contrasts')


def main():
    parser = ArgumentParser(description=__doc__)
    for lane in (*LANES, 'evaluation'):
        parser.add_argument(f'--{lane}', type=Path, default=ROOT / 'runs/model_v1' / lane / 'run01')
    parser.add_argument('--output', type=Path, default=RESEARCH / 'review.json')
    args = vars(parser.parse_args())
    output = args.pop('output')
    evaluation = args.pop('evaluation')
    review = Review(args)
    with threadpool_limits(limits=1):
        review.run()
        review.compare_evaluation(evaluation)
    report = {
        'status': 'FAIL' if review.errors else 'PASS',
        'checks': sum(review.counts.values()), 'groups': review.counts, 'errors': review.errors,
        'model_refits': 0, 'review_code_sha256': hash_file(Path(__file__)),
        'forecast_inputs': {lane: hash_file(path / 'predictions.parquet') for lane, path in args.items()},
        'independent_metrics': review.metrics, 'max_inference_absolute_error': review.max_replay_error,
        'mlp_stationary_objectives': review.stationary,
    }
    output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf8')
    print({k: report[k] for k in ('status', 'checks', 'errors')})
    return bool(review.errors)


if __name__ == '__main__':
    raise SystemExit(main())
