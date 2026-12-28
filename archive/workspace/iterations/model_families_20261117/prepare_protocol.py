from pathlib import Path
import json,hashlib
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/model_families_20261117'
OUT.mkdir(parents=True,exist_ok=True)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
reference=ROOT/'research/iterations/fund_models_20261117/protocol.json'
d={'id':'model-families-and-targets-20261117-r1','status':'draft_pending_parent_acceptance',
   'run_authorization':{'status':'pending_parent_acceptance'},
   'question':'What limits monthly equity forecasts: model family, shrinkage of the simple mean, or the common-market component of the target?',
   'reference_protocol':reference.relative_to(ROOT).as_posix(),'reference_protocol_sha256':sha(reference),
   'reference_loader':'.research_work/iterations/fund_models_20261117/study.py',
   'reference_loader_sha256':sha(ROOT/'.research_work/iterations/fund_models_20261117/study.py'),
   'frozen_inputs':json.loads(reference.read_text(encoding='utf8'))['frozen_inputs'],
   'features':'reference all9: eleven market, four old annual and five distinct new annual values, training-only median plus missing indicators',
   'groups_are_not_tuned':True,
   'raw_models':{
       'ridge':{'alpha':10000.},
       'elastic_net':{'alpha':.001,'l1_ratio':.5,'max_iter':2000,'tol':.0001,'selection':'cyclic'},
       'extra_trees':{'n_estimators':200,'max_depth':6,'min_samples_leaf':100,'max_features':.7,'n_jobs':2},
       'hgb':{'max_leaf_nodes':7,'max_iter':100,'learning_rate':.05,'min_samples_leaf':100,'l2_regularization':10.,'early_stopping':False},
       'huber':{'epsilon':1.35,'alpha':.0001,'max_iter':500,'tol':.00001},
       'mlp':{'hidden_layer_sizes':[32,16],'activation':'relu','solver':'adam','alpha':.01,'batch_size':1024,'learning_rate_init':.001,'max_iter':100,'early_stopping':False,'tol':.0001,'n_iter_no_change':101,'shuffle':True}},
   'residual_models':['ridge','hgb'],
   'controls':['zero','historical_asset_last60','pooled_equaldate_last60dates','half_shrunk_asset_to_pooled'],
   'training':{'years':[2017,2021],'last_signal_month':'2021-11','refit':'annual at first signal month-end22:30UTC','minimum_asset_labels':24,
               'labels':'signal_at,label_end,label_available_at strictly before fit_at, feature_available_at<=own signal',
               'weights':'equal total weight per training signal date, normalized to mean one',
               'preprocessing':'Within each estimator fit: training-only SimpleImputer(median,add_indicator=True,keep_empty_features=True); weighted StandardScaler for ridge,elastic_net,huber,mlp only',
               'convergence':'Retain and report warnings/n_iter/loss; never increase iterations or retune in response to evaluation performance'},
   'targets':{'raw':'next-month analytical adjusted-close ratio minus one',
              'residual_training':'subtract equal-weight mean target of each completed training date on the admitted training frame',
              'residual_evaluation':'label-only reference subtracts realized equal-weight mean on the common known-label scoring cross-section; never passed to prediction or imputation',
              'raw_reconstruction':'residual prediction plus annual frozen pooled-past-mean control only; never realized test mean',
              'missing_labels':'Forecast all common marketeligible rows, retain22unknown labels, same known-label mask for all methods'},
   'metrics':{'raw':['equal-date MSE','MAE','OOS_R2 versus same perasset historical control','diagnostic OOS_R2 versus zero forecast','RankIC','bias','runtime'],
              'zero_reference_limit':'This is ordinary analytical return versus zero, not an excess-return target net of RF; do not equate it with an excess-return literature benchmark.',
              'residual':['residual MSE','MAE','residual OOS_R2 versus residual historical-mean control','RankIC'],
              'no_cross_target_MSE_ranking':True},
   'bootstrap':{'method':'circular blocks of paired monthly MSE, not individual asset rows','block_months':6,'resamples':2000,'seed':20261117,'CI':.95,
                'contrasts':'Every raw method including two residual-to-raw reconstructions versus raw historical; two residual methods versus residual historical. Pooled control separately versus historical.',
                'multiplicity':'Unadjusted exploratory intervals, not independent confirmatory discoveries'},
   'budget':{'raw_fits':30,'residual_fits':10,'max_total_fits':40,'max_wall_seconds':1800,'threads':2,'seed':20261117,'hyperparameter_trials':0},
   'limits':['Retrospective2021cohort and provisional source/security mappings.','2017-2021already inspected and reused as development period.','No2022-2025inputs/outcomes used; full snapshot locally accessible, not unknown protected test.',
             'Analytical price-return forecast, not executable portfolio or annual-risk result.','Nine values and their missingness are a combined information packet; no causal attribution to individual fundamental ratios.',
             'Six fixed model configurations do not represent exhaustive optimization of each family.','Failed fits/nonfinite predictions stop the run; convergence warnings retained without extra attempts.']}
p=OUT/'protocol.json'
assert not p.exists(),'Preserve previous protocol'
p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(sha(p))
