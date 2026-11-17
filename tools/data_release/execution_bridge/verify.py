"""Independent output/contract checks, no changes to original components."""
from pathlib import Path
import json,hashlib
import pandas as pd
ROOT=Path(__file__).resolve().parents[3];OUT=ROOT/'data/release_v1/execution_bridge';REP=ROOT/'research/data_release_v1/execution_bridge'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
m=json.loads((OUT/'component_manifest.json').read_text('utf8'));checks=[]
def ck(name,ok):checks.append({'check':name,'passed':bool(ok)})
for item in m['inputs']+m['outputs']+[m['build_script'],m['validation']]:ck('SHA '+item['path'],sha(ROOT/item['path'])==item['sha256'])
b=pd.read_parquet(OUT/'monthly_eligibility.parquet');selected=pd.read_parquet(OUT/'eligible_monthly_keys.parquet');f=pd.read_parquet(ROOT/'data/release_v1/integration/features.parquet')
k=['security_id','source_symbol','signal_date'];ck('all feature keys preserved',b[k].equals(f[k]));ck('no feature/target columns introduced',not set(f.columns).difference(k).intersection(b.columns))
ck('exact eligible subset',b.loc[b.execution_monthly_eligible_asof].reset_index(drop=True).equals(selected.reset_index(drop=True)))
ck('both execution flags necessary',(selected.exact_monthend_execution_admitted&selected.execution_feature_eligible_253).all())
ck('all exclusions have reasons',b.loc[~b.execution_monthly_eligible_asof,'ineligible_reason'].ne('').all())
ck('strict future session only calendar',b.next_actual_execution_session.gt(b.signal_date).all())
ck('final month never filtered for unavailable future',b.loc[b.signal_date=='2021-12-31'].shape[0]==461 and selected.loc[selected.signal_date=='2021-12-31'].shape[0]==382)
ck('413 shared symbols not full433 by assumption',selected.source_symbol.nunique()==413)
ck('no labels or fits',m['counts']['labels_read']==0 and m['counts']['models_fitted']==0)
v=json.loads((REP/'validation.json').read_text('utf8'));ck('all seven market predictors match inside execution cohort',len(v['feature_comparison'])==7 and all(x['compared_rows']==len(selected) and x['mismatches']==0 for x in v['feature_comparison']))
r={'passed':sum(x['passed'] for x in checks),'failed':sum(not x['passed'] for x in checks),'checks':checks,'manifest_sha256':sha(OUT/'component_manifest.json')}
(REP/'independent_output_checks.json').write_text(json.dumps(r,indent=2)+'\n',encoding='utf8');print(json.dumps({'passed':r['passed'],'failed':r['failed'],'manifest_sha256':r['manifest_sha256']}))
if r['failed']:raise SystemExit(1)
