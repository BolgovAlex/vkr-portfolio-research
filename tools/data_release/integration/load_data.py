"""Load the retrospective conditional research cohort without fitting.

Predictors, outcomes and eligibility are separate objects. Diagnostic fields
are excluded unless include_diagnostics=True is explicitly requested.
"""
from pathlib import Path
from dataclasses import dataclass
from typing import Optional
import json,hashlib,argparse
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
KEYS=['security_id','source_symbol','signal_date']
LABEL_FIELDS=['label_end_date','label_available_at_utc','next_month_return_adjusted','next_month_excess_return_adjusted','realized_rf_next_month','realized_benchmark_next_month','label_observed']

@dataclass
class ResearchData:
    features: pd.DataFrame
    labels: pd.DataFrame
    eligibility: pd.DataFrame
    predictor_fields: tuple
    diagnostics: Optional[dict]
    manifest_path: str

def _sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def _resolve(path):
    p=Path(path)
    return p if p.is_absolute() else ROOT/p
def _entries(manifest):
    for key in ['files','inputs','outputs','input_versions']:
        values=manifest.get(key,[])
        if isinstance(values,dict):
            for name,value in values.items():
                if isinstance(value,str) and len(value)==64:yield {'path':name,'sha256':value}
                elif isinstance(value,dict):yield dict(value,path=value.get('path',value.get('file',name)))
        elif isinstance(values,list):
            for value in values:
                if isinstance(value,dict) and ('path' in value or 'file' in value):yield dict(value,path=value.get('path',value.get('file')))

def load_data(root_manifest='data/release_v1/manifest.json',verify_component_files=False,include_diagnostics=False):
    """Validate keys/timing and load data; never impute, drop labels or fit.

    root_manifest is the canonical release manifest. Component file hashing
    is optional because it can include large source files. Shape/key/timing
    checks and predictor allowlisting always run.
    """
    root_path=_resolve(root_manifest)
    if not root_path.exists():raise FileNotFoundError('Canonical release manifest missing: '+str(root_path))
    root=json.loads(root_path.read_text(encoding='utf8'))
    component_ref=root['components']['integration']
    component_path=_resolve(component_ref['manifest'] if isinstance(component_ref,dict) else component_ref)
    component=json.loads(component_path.read_text(encoding='utf8'))
    if component.get('status')!='PASS':raise ValueError('Integration component is not independently verified PASS')
    if verify_component_files:
        manifests=[root]
        for ref in root['components'].values():
            filename=ref.get('manifest') if isinstance(ref,dict) else ref
            if filename:manifests.append(json.loads(_resolve(filename).read_text(encoding='utf8')))
        checked={}
        for manifest in manifests:
            for entry in _entries(manifest):
                if not entry.get('sha256'):continue
                path=_resolve(entry['path']);expected=entry['sha256']
                if path==root_path:continue # Root manifest cannot hash itself.
                if path in checked and checked[path]!=expected:raise ValueError('Contradictory manifest hashes: '+str(path))
                if path not in checked and _sha(path)!=expected:raise ValueError('Release file changed: '+str(path))
                checked[path]=expected
    contract_entry=next(x for x in component['outputs'] if x['path'].endswith('/field_contract.json'))
    contract=json.loads(_resolve(contract_entry['path']).read_text(encoding='utf8'))
    allowed=contract['predictor_allowlist'];pointers=component['pointers']
    saved_features=pd.read_parquet(_resolve(pointers['features']))
    if saved_features.columns.tolist()!=KEYS+allowed:raise ValueError('Saved features violate predictor allowlist')
    features=saved_features[KEYS+allowed].copy()
    saved_labels=pd.read_parquet(_resolve(pointers['labels']))
    labels=saved_labels[KEYS+LABEL_FIELDS].copy()
    saved_eligibility=pd.read_parquet(_resolve(pointers['eligibility_diagnostics']))
    eligibility=saved_eligibility[KEYS+['eligible_asof']].copy()
    for name,frame in [('features',features),('labels',labels),('eligibility',eligibility)]:
        if frame.duplicated(KEYS).any():raise ValueError('Duplicate keys in '+name)
    feature_keys=set(map(tuple,features[KEYS].values));label_keys=set(map(tuple,labels[KEYS].values))
    eligible_keys=set(map(tuple,eligibility.loc[eligibility.eligible_asof,KEYS].values))
    if feature_keys!=label_keys or feature_keys!=eligible_keys:raise ValueError('Feature, label and eligibility keys differ')
    sessions=pd.read_csv(ROOT/'data/release_v1/market_inputs/sessions.csv')
    endpoints=sessions.groupby(sessions.session_date.str[:7]).session_date.max().tolist()
    consecutive=dict(zip(endpoints,endpoints[1:]+[None]))
    if not set(features.signal_date)<=set(endpoints):raise ValueError('Non-month-end signal date')
    if not features.signal_date.between('2007-01-01','2021-12-31').all():raise ValueError('Signal outside release period')
    observed=labels.loc[labels.label_observed]
    if not observed.label_end_date.le('2021-12-31').all():raise ValueError('Future outcome after release period')
    if not all(r.label_end_date==consecutive[r.signal_date] for r in observed.itertuples()):raise ValueError('Skipped outcome calendar endpoint')
    if not observed.label_end_date.gt(observed.signal_date).all():raise ValueError('Outcome does not follow signal')
    if not pd.to_datetime(observed.label_available_at_utc,utc=True).gt(pd.to_datetime(observed.signal_date,utc=True)).all():raise ValueError('Invalid outcome availability')
    availability=sessions.set_index('session_date').daily_bar_available_at_utc.to_dict()
    if not pd.to_datetime(observed.label_available_at_utc,utc=True).eq(pd.to_datetime(observed.label_end_date.map(availability),utc=True)).all():raise ValueError('Outcome availability differs from calendar')
    if not labels.loc[~labels.label_observed,'next_month_return_adjusted'].isna().all():raise ValueError('Missing label replaced with a number')
    if np.isinf(features[allowed].to_numpy(float)).any():raise ValueError('Infinite predictor value')
    diagnostics=None
    if include_diagnostics:
        diagnostics={'eligibility':saved_eligibility,'labels':saved_labels,'fundamentals':pd.read_parquet(_resolve(pointers['fundamental_diagnostics']))}
    return ResearchData(features,labels,eligibility,tuple(allowed),diagnostics,str(root_path))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--root-manifest',default='data/release_v1/manifest.json');parser.add_argument('--verifycomponentfiles',action='store_true');parser.add_argument('--smoke',action='store_true');args=parser.parse_args()
    data=load_data(args.root_manifest,args.verifycomponentfiles)
    print(json.dumps({'status':'PASS','feature_rows':len(data.features),'label_rows':len(data.labels),'eligibility_rows':len(data.eligibility),'predictor_count':len(data.predictor_fields),'observed_labels':int(data.labels.label_observed.sum()),'missing_labels_preserved':int((~data.labels.label_observed).sum()),'diagnostics_loaded':data.diagnostics is not None,'models_fitted':0}))
