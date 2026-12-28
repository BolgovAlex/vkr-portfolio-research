"""Count registered fresh common support. No model fit or outcome-value metric."""
import importlib.util
import json
from pathlib import Path

script = Path(__file__).with_name('run_forecast_pilot.py')
spec = importlib.util.spec_from_file_location('forecast_pilot', script)
pilot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pilot)
pilot.imports()
pd, np, root = pilot.pd, pilot.np, pilot.ROOT
cfgpath = root/'research/first_research/forecast_pilot_protocol_r2.json'
cfg = json.loads(cfgpath.read_text(encoding='utf8'))
prepared = root/'research/first_research/runs/price_features_prepare_20261117_02/prepared_panel.csv.gz'
panel = pd.read_csv(prepared, parse_dates=['signal_date'])
for c in ['signal_at', 'feature_available_at', 'label_end', 'label_available_at']:
    panel[c] = pd.to_datetime(panel[c], utc=True)
matched, admission = pilot.fundamental_join(panel, cfg)
if matched is None:
    raise ValueError('Fresh fundamentals not admitted')
common = matched[matched['market_features_complete']].copy()
years = []
all_scored_counts = []
for year in range(cfg['split']['pilot_evaluation_signal_years'][0], cfg['split']['pilot_evaluation_signal_years'][1]+1):
    selection = common[(common['signal_date'].dt.year == year) & (common['signal_month'] <= cfg['split']['last_scored_signal_month'])]
    expected = panel[(panel['signal_date'].dt.year == year) & (panel['signal_month'] <= cfg['split']['last_scored_signal_month'])]['signal_date'].unique()
    fit_at = pd.Timestamp(str(selection['signal_date'].min().date())+'T22:30:00Z')
    train = common[pilot.causal_training_mask(common, fit_at)]
    counts = train.groupby('instrument_id').size()
    eligible = counts[counts >= cfg['split']['minimum_training_labels_per_asset']].index
    train = train[train['instrument_id'].isin(eligible)]
    test = selection[selection['instrument_id'].isin(eligible)]
    forecast_counts = test.groupby('signal_date').size()
    scored_counts = test[np.isfinite(test['target'])].groupby('signal_date').size()
    assert set(expected) == set(forecast_counts.index) == set(scored_counts.index)
    assert len(train) >= cfg['split']['minimum_train_rows']
    assert scored_counts.min() >= cfg['fundamental_track']['minimum_scored_assets_per_date']
    years.append({'year': year, 'fit_at': fit_at.isoformat(), 'train_rows': len(train),
                  'eligible_assets': len(eligible), 'dates': len(forecast_counts),
                  'min_forecast_assets_per_date': int(forecast_counts.min()),
                  'max_forecast_assets_per_date': int(forecast_counts.max()),
                  'min_scored_assets_per_date': int(scored_counts.min()),
                  'max_scored_assets_per_date': int(scored_counts.max()),
                  'forecast_rows': len(test), 'known_label_rows': int(scored_counts.sum())})
    all_scored_counts.extend(int(x) for x in scored_counts)
result = {'status': 'passed_fresh_common_support_preflight_not_model_result', 'model_fit_performed': False,
          'outcome_value_metrics_computed': False, 'configuration_sha256': pilot.sha(cfgpath),
          'runner_sha256': pilot.sha(script), 'preflight_code_sha256': pilot.sha(Path(__file__)),
          'prepared_panel_sha256': pilot.sha(prepared), 'fundamental_input_admission': admission,
          'common_rows_before_market_feature_filter': len(matched), 'complete_common_rows': len(common),
          'minimum_scored_assets_per_date': min(all_scored_counts), 'years': years}
output = root/'research/first_research/fundamental_common_support_preflight_r2.json'
if output.exists():
    raise FileExistsError('Do not overwrite preflight evidence')
pilot.dump(output, result)
print(json.dumps({k:v for k,v in result.items() if k!='fundamental_input_admission'}))
