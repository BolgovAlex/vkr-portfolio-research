"""Date-level evaluation and paired uncertainty on frozen S05 scores."""

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from tools.model_v1.stacking import equal_date_weights
from tools.s05_final.run import paired_bootstrap


LEVEL_MODELS = ('zero', 'historical', 'history_shrunk', 'ridge_market', 'ridge_presence',
                'ridge_age', 'ridge_cfo', 'ridge_age_common', 'ridge_cfo_common', 'tree_return')
RANK_MODELS = ('historical', 'reversal', 'reversal_shifted', 'fixed_mix', 'ridge_market',
               'ridge_presence', 'ridge_age', 'ridge_cfo', 'ridge_age_common', 'ridge_cfo_common',
               'tree_return', 'tree_grade', 'tree_group')
PROB_MODELS = ('prob_history', 'prob_vol', 'prob_signals', 'prob_oof')
PAIRS = {'ridge_age_common', 'ridge_cfo_common'}
HIGHER_IS_BETTER = {'rank_ic'}


def rank_metrics(scored, known, model, fraction):
    rank = known[model].rank()
    target = known.y.rank()
    agreement = rank.corr(target) if rank.nunique() > 1 and target.nunique() > 1 else np.nan
    selection = scored.sort_values([model, 'security_id'])
    size = max(1, int(np.ceil(fraction * len(selection))))
    top, bottom = selection.iloc[-size:].y, selection.iloc[:size].y
    return {
        'rank_ic': agreement, 'top_return': top.mean(), 'top_excess': top.mean() - known.y.mean(),
        'quintile_spread': top.mean() - bottom.mean(), 'quintile_size': size,
        'top_outcomes': int(top.count()), 'bottom_outcomes': int(bottom.count()),
    }


def rate_metrics(scored, known, model, cfg):
    p = known[model]
    actual = known.downside_observed
    clip = cfg['probability_clip']
    bounded_p = p.clip(clip, 1 - clip)
    return {
        'brier': ((p - actual) ** 2).mean(),
        'log_loss': -(actual * np.log(bounded_p) + (1 - actual) * np.log1p(-bounded_p)).mean(),
        'auc': roc_auc_score(actual, p) if actual.nunique() == 2 else np.nan,
        'predicted_share': p.mean(), 'predicted_share_all_rows': scored[model].mean(),
        'observed_share': actual.mean(), 'share_error': p.mean() - actual.mean(),
        'share_sq_error': (p.mean() - actual.mean()) ** 2,
    }


def monthly_metrics(main, cfg):
    rows = []
    for date, full in main.groupby('signal_date'):
        for support, scored in [('full', full), ('cfo_common', full.loc[full.cfo_present])]:
            known = scored.loc[scored.y.notna()]
            if known.empty:
                continue
            for model in dict.fromkeys((*LEVEL_MODELS, *RANK_MODELS, *PROB_MODELS)):
                if model in PAIRS and support != 'cfo_common':
                    continue
                if model in PROB_MODELS and support != 'full':
                    continue
                assert np.isfinite(scored[model]).all()
                item = {
                    'signal_date': date, 'support': support, 'model': model, 'scored_rows': len(scored),
                    'observed_rows': len(known),
                }
                if model in LEVEL_MODELS:
                    signal = known[model] - scored[model].mean()
                    item.update(mse_level=float((known.level.iloc[0] - known.y.mean()) ** 2),
                                mse_absolute=((known.level + signal - known.y) ** 2).mean(),
                                mse_residual=((signal - (known.y - known.y.mean())) ** 2).mean())
                if model in RANK_MODELS:
                    item.update(rank_metrics(scored, known, model, cfg['quintile_fraction']))
                if model in PROB_MODELS:
                    item.update(rate_metrics(scored, known, model, cfg))
                rows.append(item)
    return pd.DataFrame(rows)


def calibration(main, cfg):
    data = main.loc[main.downside_observed.notna()]
    edges = cfg['calibration_bin_edges']
    rows = []
    for model in PROB_MODELS:
        sample = data[['signal_date', 'downside_observed', model]].copy()
        sample['weight'] = equal_date_weights(sample.signal_date)
        sample['bin'] = pd.cut(sample[model], edges, right=True, include_lowest=True)
        for band, subset in sample.groupby('bin', observed=True):
            rows.append({
                'model': model, 'bin': str(band), 'rows': len(subset),
                'dates': subset.signal_date.nunique(),
                'weighted_proportion': subset.weight.sum() / len(sample),
                'mean_predicted': np.average(subset[model], weights=subset.weight),
                'observed_fraction': np.average(subset.downside_observed, weights=subset.weight),
            })
    return pd.DataFrame(rows)


def paired_contrasts(monthly, cfg):
    rng = np.random.default_rng(cfg['seed'])
    bootstrap = cfg['bootstrap']
    rows = []
    for family, pairs in cfg['primary_contrasts'].items():
        alpha = bootstrap['alpha'] / len(pairs)
        for metric, candidate, control in pairs:
            support = 'cfo_common' if candidate in PAIRS or control in PAIRS else 'full'
            subset = monthly.loc[monthly.support.eq(support)]
            grid = subset.pivot(index='signal_date', columns='model', values=metric)
            both = grid[[candidate, control]].dropna()
            assert len(both) > bootstrap['block_months']
            assert (np.diff(both.index.to_period('M').asi8) == 1).all()
            delta = both[candidate] - both[control]
            if metric not in HIGHER_IS_BETTER:
                delta = -delta
            points = paired_bootstrap(
                delta.to_numpy(), rng, blocks=bootstrap['block_months'], replicates=bootstrap['replicates'])
            lo, hi = np.quantile(points, [alpha / 2, 1 - alpha / 2])
            earlier = delta.index.year < cfg['era_split_year']
            rows.append({
                'family': family, 'metric': metric, 'candidate': candidate, 'control': control,
                'support': support, 'months': len(delta), 'candidate_mean': both[candidate].mean(),
                'control_mean': both[control].mean(), 'improvement': delta.mean(),
                'lower_95_familywise': lo, 'upper_95_familywise': hi,
                'improvement_first_era': delta.loc[earlier].mean(),
                'improvement_second_era': delta.loc[~earlier].mean(),
            })
    return pd.DataFrame(rows)


def evaluate(result, cfg, out):
    main = result.loc[result.signal_date.dt.year.ge(cfg['evaluation_first_year'])]
    known = main.y.notna()
    assert np.isfinite(main[list(PROB_MODELS)]).all().all()
    assert main[list(PROB_MODELS)].ge(0).all().all() and main[list(PROB_MODELS)].le(1).all().all()
    monthly = monthly_metrics(main, cfg)
    monthly.to_csv(out / 'monthly.csv', index=False)
    summary = (
        monthly.drop(columns='signal_date').groupby(['support', 'model']).mean(numeric_only=True)
        .join(monthly.groupby(['support', 'model']).signal_date.nunique().rename('months')).reset_index()
    )
    summary.to_csv(out / 'summary.csv', index=False)
    calibration(main, cfg).to_csv(out / 'calibration.csv', index=False)
    contrasts = paired_contrasts(monthly, cfg)
    contrasts.to_csv(out / 'contrasts.csv', index=False)
    cfo = main.cfo_present
    coverage = {
        'prediction_rows': len(result), 'prediction_dates': int(result.signal_date.nunique()),
        'evaluation_period': [main.signal_date.min().date().isoformat(), main.signal_date.max().date().isoformat()],
        'evaluation_rows_scored': len(main), 'evaluation_dates_scored': int(main.signal_date.nunique()),
        'evaluation_rows_observed': int(known.sum()),
        'evaluation_dates_observed': int(main.loc[known, 'signal_date'].nunique()),
        'evaluation_last_observed_signal': main.loc[known, 'signal_date'].max().date().isoformat(),
        'evaluation_rows_unobserved': int((~known).sum()),
        'evaluation_rows_cfo_scored': int(cfo.sum()),
        'evaluation_rows_cfo_observed': int((known & cfo).sum()),
        'evaluation_observed_statuses': main.status.value_counts().to_dict(),
    }
    gate = contrasts.loc[contrasts.family.eq('downside_gate')]
    rank_gate = contrasts.loc[contrasts.family.eq('ranking') & contrasts.candidate.eq('tree_group')]
    decision = {
        'probability_statistical_gate_pass': bool(gate.lower_95_familywise.gt(0).all()),
        'probability_gate_tests_passed': int(gate.lower_95_familywise.gt(0).sum()),
        'probability_gate_tests': len(gate),
        'group_rank_statistical_gate_pass': bool(rank_gate.lower_95_familywise.gt(0).all()),
        'group_rank_gate_tests_passed': int(rank_gate.lower_95_familywise.gt(0).sum()),
        'group_rank_gate_tests': len(rank_gate),
        'nominal_horizon_eligible': False,
    }
    return coverage, decision
