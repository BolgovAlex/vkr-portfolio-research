"""Audit saved S05 forecasts and reproduce the frozen run in a temporary folder."""

from argparse import ArgumentParser
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
from scipy.special import expit, logit
from sklearn.metrics import brier_score_loss, mean_squared_error

from tools.model_v1.common import dump, read, sha
from tools.s05_expanded.run import KEYS, REPORT, ROOT, RUNS, fit_year, load_panel, receipts, run


def verify(out):
    cfg = read(REPORT / 'protocol.json')
    frozen = read(REPORT / 'prefit.json')
    assert receipts() == {key: value for key, value in frozen.items() if key != 'frozen_at'}
    result = read(out / 'run.json')
    assert result['status'] == 'complete'
    for filename, digest in result['outputs'].items():
        assert sha(out / filename) == digest, filename
    ledger = [json.loads(line) for line in (out / 'attempts.jsonl').read_text(encoding='utf8').splitlines()]
    attempts = pd.DataFrame(ledger)
    expected_count = (
        (cfg['last_year'] - cfg['oof_first_year'] + 1) * (cfg['fit_specification_budget'] - 1)
        + cfg['last_year'] - cfg['evaluation_first_year'] + 1
    )
    assert len(attempts) == 2 * expected_count
    assert set(attempts.status) == {'started', 'complete'}
    assert attempts.groupby(['year', 'model']).status.nunique().eq(2).all()
    complete = attempts.loc[attempts.status.eq('complete')].set_index(['year', 'model'])
    asof = pd.to_datetime(complete.index.get_level_values('year').astype(str) + '-01-01', utc=True)
    assert (pd.to_datetime(complete.last_label_available, utc=True) < asof).all()

    panel = load_panel(cfg)
    forecasts = pd.read_parquet(out / 'predictions.parquet')
    cutoff = pd.Timestamp(cfg['development_end'])
    assert forecasts.signal_date.max() == cutoff
    expected = panel.loc[panel.signal_date.dt.year.ge(cfg['oof_first_year'])]
    pd.testing.assert_frame_equal(forecasts[KEYS], expected[KEYS].reset_index(drop=True))
    probabilities = pd.read_parquet(out / 'downside_oof.parquet')
    pd.testing.assert_frame_equal(probabilities, forecasts[probabilities.columns], check_exact=True)
    pd.testing.assert_frame_equal(forecasts[[*KEYS, 'y', 'status', 'label_end_date', 'available_at_utc']],
                                  expected[[*KEYS, 'y', 'status', 'label_end_date', 'available_at_utc']]
                                  .reset_index(drop=True), check_exact=True)
    summary = pd.read_csv(out / 'summary.csv').set_index(['support', 'model'])

    # Recover the forecast used at each date directly from the persisted fit intercept/slope.
    for year, current in forecasts.groupby(forecasts.signal_date.dt.year):
        boundary = pd.Timestamp(f'{year}-01-01T00:00:00Z')
        past_available = (
            panel.signal_at_utc.lt(boundary) & panel.available_at_utc.lt(boundary) &
            panel.label_end_date.lt(boundary.tz_localize(None)) & panel.y.notna())
        cutoff_start = panel.loc[past_available, 'signal_date'].drop_duplicates().sort_values().iloc[
            -cfg['window_signal_dates']]
        conditional = panel.loc[past_available & panel.signal_date.ge(cutoff_start)]
        observed_cfo = conditional.loc[conditional.cfo_present]
        for model in ('ridge_age_common', 'ridge_cfo_common'):
            assert len(observed_cfo) == complete.at[(year, model), 'training_rows']
            assert current[model].notna().equals(current.cfo_present)
        expected_rate = conditional.groupby('signal_date').downside_observed.mean().mean()
        np.testing.assert_allclose(current.prob_history, expected_rate, rtol=0, atol=2e-15)
        if year < cfg['evaluation_first_year']:
            assert current.prob_oof.isna().all()
            continue
        prior = forecasts.loc[forecasts.signal_at_utc.lt(boundary) &
                              forecasts.label_end_date.lt(boundary.tz_localize(None)) &
                              forecasts.available_at_utc.lt(boundary) & forecasts.y.notna()]
        assert prior.fit_at_utc.lt(prior.signal_at_utc).all()
        assert prior.base_train_label_available_max_at_utc.lt(prior.fit_at_utc).all()
        calibrated = complete.loc[(year, 'prob_oof')]
        assert len(prior) == calibrated.training_rows
        assert prior.signal_date.nunique() == calibrated.training_date_count
        clip = cfg['probability_clip']
        expected_p = expit(calibrated.intercept[0] + calibrated.coefficient[0][0] *
                           logit(current.prob_signals.clip(clip, 1 - clip)))
        np.testing.assert_allclose(current.prob_oof, expected_p, rtol=0, atol=2e-15)

    main = probabilities.loc[probabilities.signal_date.dt.year.ge(cfg['evaluation_first_year'])]
    observed = main.loc[main.y.notna()]
    observed_event = observed.y.le(cfg['downside_threshold'])
    assert np.array_equal(observed_event, observed.downside_observed)
    assert main.loc[main.y.isna(), 'downside_observed'].isna().all()
    assert main.loc[main.y.isna(), 'prob_oof'].notna().all()
    observed = observed.assign(event=observed_event)
    for model in ('prob_history', 'prob_vol', 'prob_signals', 'prob_oof'):
        brier = np.mean([brier_score_loss(group.event, group[model])
                         for _, group in observed.groupby('signal_date')])
        shares = observed.groupby('signal_date')[[model, 'event']].mean()
        share_mse = mean_squared_error(shares.event, shares[model])
        np.testing.assert_allclose([brier, share_mse],
                                   summary.loc[('full', model), ['brier', 'share_sq_error']].to_numpy(dtype=float),
                                   rtol=0, atol=2e-15)

    year = 2018
    boundary = pd.Timestamp(f'{year}-01-01T00:00:00Z')
    holding = forecasts.loc[forecasts.signal_date.dt.year.lt(year)].copy()
    future = panel.copy()
    unread_labels = future.available_at_utc.ge(boundary) & future.y.notna()
    future.loc[unread_labels, 'y'] = 10.0
    future.loc[unread_labels, 'downside_observed'] = 0
    future_features = future.signal_date.dt.year.gt(year)
    future.loc[future_features, ['log_volatility', 'reversal', 'cfo_rank']] = -10.0
    future_oof = holding.available_at_utc.ge(boundary) & holding.y.notna()
    holding.loc[future_oof, 'y'] = -0.99
    holding.loc[future_oof, 'downside_observed'] = 1
    holding.loc[future_oof, 'prob_signals'] = 0.999
    perturbed = fit_year(future, [holding], year, cfg, lambda *args: nullcontext({}))
    fit_models = cfg['fitted_specifications']
    pd.testing.assert_frame_equal(
        perturbed[[*KEYS, *fit_models]].reset_index(drop=True),
        forecasts.loc[forecasts.signal_date.dt.year.eq(year), [*KEYS, *fit_models]].reset_index(drop=True),
        check_exact=True,
    )

    with TemporaryDirectory(prefix='vkr-s05-replay-') as tmp:
        repeat = Path(tmp) / 'repeat'
        run(repeat, cfg, frozen)
        repeated = read(repeat / 'run.json')['outputs']
        assert repeated == result['outputs']
    return {
        'status': 'checks_passed', 'run': str(out.relative_to(ROOT)), 'fit_attempts_checked': expected_count,
        'forecast_rows_checked': len(forecasts), 'probability_metrics_recomputed': 8,
        'all_output_hashes_repeated': True, 'repeated_files': list(repeated),
        'future_label_and_feature_mutation': {'year': year, 'changed_panel_labels': int(unread_labels.sum()),
                                              'changed_oof_rows': int(future_oof.sum()),
                                              'changed_future_features': int(future_features.sum()),
                                              'identical_model_scores': len(fit_models)},
        'verification_source_sha256': sha(Path(__file__)),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('run_id', nargs='?', default='run01')
    args = parser.parse_args()
    output = RUNS / args.run_id
    verification = verify(output)
    dump(output / 'verification.json', verification)
    print(verification)


if __name__ == '__main__':
    main()
