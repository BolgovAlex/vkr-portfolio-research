"""Create the release manifest after successful no-fit data checks and review."""
from pathlib import Path
from datetime import datetime,timezone
import json,hashlib,platform

ROOT=Path(__file__).resolve().parents[2]
DATA=ROOT/'data/release_v1'
REPORT=ROOT/'research/data_release_v1'
def read(p):return json.loads((ROOT/p).read_text(encoding='utf8'))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,obj):p.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')

def main():
    components={
      'identity':{'manifest':'research/data_release_v1/identity/identity_release_freeze.json'},
      'prices':{'manifest':'data/release_v1/prices/component_manifest.json'},
      'fundamentals':{'manifest':'data/release_v1/fundamentals/component_manifest.json'},
      'dividends':{'manifest':'data/release_v1/dividends/component_manifest.json'},
      'market_inputs':{'manifest':'data/release_v1/market_inputs/manifest.json'},
      'integration':{'manifest':'data/release_v1/integration/component_manifest.json'},
      'execution_bridge':{'manifest':'data/release_v1/execution_bridge/component_manifest.json'}}
    integration=read(components['integration']['manifest']);price=read(components['prices']['manifest'])
    assert integration['status']=='PASS',integration['status']
    for path in ['research/data_release_v1/identity/verification.json','research/data_release_v1/fundamentals/issuer_layer_v5/verification.json','research/data_release_v1/integration/verification.json','research/data_release_v1/market_dividends_review.json','research/data_release_v1/independent_price_review/review.json']:
        result=read(path);assert result['status']=='PASS',(path,result.get('status'))
    pricecheck=read('research/data_release_v1/prices/validation.json')
    assert pricecheck['failed']==0 and pricecheck['passed']>0
    assert read('data/release_v1/execution_bridge/component_manifest.json')['status']=='PASS'
    assert read('research/data_release_v1/execution_bridge/independent_output_checks.json')['failed']==0
    for name,c in components.items():c['sha256']=sha(ROOT/c['manifest'])
    identity=read('research/data_release_v1/identity/identity_release_freeze.json')
    assert price['identity_master_sha256']==identity['files']['data/release_v1/identity/security_master.csv']
    assets=read('research/data_release_v1/external_assets.json')
    assert all(a['status']=='uploaded_and_server_digest_verified' for a in assets['private_release_assets'])
    contract=read('research/data_release_v1/contract.json')
    contract['status']='ready_restricted_research_release'
    contract['accepted_scope']='Conditional retrospective research cohort v1. Hard blockers repaired or quarantined before admission; no full historical/PIT market certification.'
    contract['completed_at']=datetime.now(timezone.utc).isoformat()
    dump(REPORT/'contract.json',contract)
    excluded={'raw','raw_sec','__pycache__'}
    files=[]
    for folder in [DATA,REPORT,ROOT/'tools/data_release']:
        for p in folder.rglob('*'):
            if not p.is_file() or excluded.intersection(p.relative_to(folder).parts):continue
            if p==DATA/'manifest.json' or p.suffix in {'.pyc','.pyo'}:continue
            files.append(p)
    files.extend(ROOT/p for p in ['requirements/data.txt','README.md','ROADMAP.md','SETUP.md','AGENTS.md','research/contracts/protocol_draft.json','research/contracts/data_catalog.json','research/acceptance_criteria.md'])
    manifest={'id':'data-release-v1-20261117','status':'PASS_restricted_research_scope','created_at':datetime.now(timezone.utc).isoformat(),
      'components':components,'analytical_counts':integration['counts'],'price_counts':price['counts'],
      'models_fitted_in_this_task':0,'historical_first_vintage_proven':False,'complete_survivorship_free_market':False,
      'admission':'Features, labels, analytical prices, nominal execution intervals and quarantines are separate. See research/data_release_v1/README.md; restrictions are part of the release.',
      'canonical_fundamental_build':'issuer_layer_v5','raw_sources_manifest':'research/data_release_v1/external_assets.json',
      'reproduction':'research/data_release_v1/REPRODUCE.md','python':platform.python_version(),
      'files':[{'path':p.relative_to(ROOT).as_posix(),'sha256':sha(p),'bytes':p.stat().st_size} for p in sorted(set(files))]}
    dump(DATA/'manifest.json',manifest)
    print(json.dumps({'status':manifest['status'],'files':len(manifest['files']),'feature_rows':integration['counts']['admitted_feature_rows'],'symbols':integration['counts']['admitted_symbols'],'models_fitted':0}))

if __name__=='__main__':main()
