"""Create the pre-fit fixed experiment configuration; no outcomes inspected."""
from pathlib import Path
import hashlib,json
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/fund_models_20261117'
cfg=json.loads((ROOT/'research/first_research/forecast_pilot_protocol_r2.json').read_text(encoding='utf8'))
cfg['id']='expanded-fundamental-ablation-20261117-r1'
cfg['status']='draft_pending_parent_acceptance'
cfg['run_authorization']={'status':'pending_parent_acceptance'}
cfg['question']='Do five separately defined annual SEC features improve fixed Ridge or shallow boosting forecasts relative to market inputs, and relative to the earlier four-field set, on exactly the same market-eligible rows?'
cfg['study_type']='development_reuse_exploratory_feature_ablation'
cfg['old_feature_names']=cfg['fundamental_track']['fundamental_columns']
cfg['expanded_feature_names']=['cash_to_assets','liabilities_to_assets','total_equity_including_nci_to_assets','consolidated_profit_to_assets_end','asset_growth_same_filing']
market=cfg['market_features'];old=cfg['old_feature_names'];new=['new_'+x for x in cfg['expanded_feature_names']]
cfg['feature_groups']={'market':market,'old4':market+old,'new5':market+new,'all9':market+old+new}
cfg['study_inputs']={
 'prepared_panel':'research/first_research/runs/forecast_pilot_20261117_r2_01/prepared_panel.csv.gz',
 'old_features':'data/first_research_us/fundamental_inputs/monthly_features_fresh.csv',
 'old_admission':'data/first_research_us/fundamental_inputs/feature_admission_fresh.json',
 'new_features':'data/iterations/fundamentals_20261117/monthly_features_long.csv.gz',
 'new_admission':'research/iterations/fundamentals_20261117/feature_admission.json'}
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
cfg['frozen_inputs']={p:sha(ROOT/p) for p in cfg['study_inputs'].values()}
cfg['base_code_sha256']=sha(ROOT/'.research_work/first_research/forecast/run_forecast_pilot.py')
cfg['budget'].update(max_total_estimator_fits=40,max_candidate_configurations=8,max_wall_seconds=1800)
cfg['fixed_models']={'ridge_alpha':10000,'hgb_max_leaf_nodes':7,'hgb_max_iter':100,'source':'Transferred fixed values chosen by the earlier market-only2014-2016 selection; not retuned for new feature groups.','annual_fits':'4groups*2families*5years=40','hyperparameter_trials':0}
cfg['feature_rules']['imputation']='Per fit, train-only median+missing indicators for old/new fields; keep all-empty training columns as technical zero+flag. Same marketeligible support across all groups. No missing-feature row filter, no forwardfill beyond source550day gate.'
cfg['feature_rules']['outlier_policy']='No outcome-based winsorization or deletion. Source-verified CBOE assetgrowth extreme retained.'
cfg['fundamental_track']['minimum_nonmissing_fundamental_fields']=0
cfg['fundamental_track']['scope']='Earlier complete-case pair is not reused. All groups evaluated on same marketeligible sample, fundamental missingness encoded by train-only transformations.'
cfg['bootstrap']={'method':'circular moving-block bootstrap of paired monthly equal-date MSE, not asset rows','block_months':6,'resamples':2000,'CI':.95,'seed':20261117,'primary_contrasts_per_family':[['new5','market'],['all9','old4']],'multiplicity':'Unadjusted exploratory intervals; four contrasts not independent confirmatory tests.'}
cfg['study_limits']=['2021retrospectivecohort, provisional identities and saved mixed-provider prices.','Analytical adjusted-return proxy, not executable portfolio return.','2017-2021period already inspected in earlier work; current study openly reuses development data.','No2022-2025inputs, outcomes or selection used. Full raw historical source remains locally accessible, not protected unknown test.','Different SEC concepts retain distinct names; no silent replacement of parent equity/NI.','Current issuer mappings and source retrieval2026 do not establish first-vintage PIT history.','No portfolio, Kelly weights, costs or annual VaR evaluated.','Five features are data candidates; no investment-method winner is selected by this forecast experiment.']
# The old market-selection design is historical context only, not active here.
cfg['active_selection']='None. No parameter search or ensemble selection in this experiment.'
cfg['active_evaluation_period']=['2017-01','2021-11']
cfg['not_claimed']=cfg['study_limits']
cfg['revision']={'purpose':'New feature information ablation; old experiment and inputs unchanged'}
OUT.mkdir(parents=True,exist_ok=True)
assert not (OUT/'protocol.json').exists()
(OUT/'protocol.json').write_text(json.dumps(cfg,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(sha(OUT/'protocol.json'))
