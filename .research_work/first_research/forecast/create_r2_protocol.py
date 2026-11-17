"""Create the pre-fit freshness revision, without modifying accepted r1."""
import copy
import hashlib
import json
from pathlib import Path

root = Path(__file__).resolve().parents[3]
source = root/'research/first_research/forecast_pilot_protocol.json'
target = root/'research/first_research/forecast_pilot_protocol_r2.json'
if target.exists():
    raise FileExistsError('Preserve revisions; do not overwrite an existing r2')
cfg = json.loads(source.read_text(encoding='utf-8-sig'))
cfg['id'] = 'forecast-pilot-20261117-r2'
cfg['status'] = 'draft_pending_parent_acceptance'
cfg['run_authorization'] = {'status': 'pending_parent_acceptance', 'scope': 'Exploratory forecast research only; G1/G2 remain open'}
cfg['revision'] = {
    'supersedes_protocol_id': 'forecast-pilot-20261117-r1',
    'reason': 'Before any research estimator fit or inspection of model outcomes, parent found stale reporting carry-forwards. Apply a preselected reporting age <=550 calendar days. Dates, models, grids, feature definitions and fit budgets otherwise unchanged.',
    'origin': 'Parent research decision before any fit',
    'previous_protocol_sha256_at_revision': hashlib.sha256(source.read_bytes()).hexdigest(),
    'archived_previous_runner': '.research_work/first_research/forecast/archive/run_forecast_pilot_r1_before_freshness.py',
    'archived_previous_runner_sha256': 'c335c4b8cc7496fb91d8f66dd3ab907a669561eecba41db821687c43d789cdfd',
    'fits_before_revision': 0,
    'model_outcomes_inspected_before_revision': False
}
cfg['inputs']['fundamentals'] = 'data/first_research_us/fundamental_inputs/monthly_features_fresh.csv'
cfg['inputs']['fundamental_admission'] = 'data/first_research_us/fundamental_inputs/feature_admission_fresh.json'
cfg['fundamental_track']['maximum_reporting_age_days'] = 550
cfg['fundamental_track']['freshness_rule'] = '0 <= signal_date - period_end <=550 calendar days; stale records excluded before common support and before any fit; no future replacement or result-dependent relaxation'
cfg['fundamental_track']['input_integrity'] = 'The actual fundamental CSV SHA256 must equal the parent-accepted admission monthly_features_sha256 both before and after CSV reading. Admission cap must equal registered cap.'
cfg['causal_checks_before_fit'].extend([
    'fundamental declared CSV SHA checked before and after read; mismatch or concurrent mutation fails',
    'freshness boundary550 included,551 excluded; future filing unavailable'
])
target.write_text(json.dumps(cfg, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
print(json.dumps({'created': str(target), 'sha256': hashlib.sha256(target.read_bytes()).hexdigest()}))
