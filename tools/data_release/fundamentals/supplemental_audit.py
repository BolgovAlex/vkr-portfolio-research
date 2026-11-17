"""Data diagnostics only: quarterly/YTD distinction and quarantined current SIC."""
from pathlib import Path
from collections import Counter
from datetime import date
import json,csv,argparse
import pandas as pd
ROOT=Path(__file__).resolve().parents[3]
def main(build_id):
    report=ROOT/'research/data_release_v1/fundamentals'/build_id
    sources=json.loads((report/'source_register.json').read_text(encoding='utf8'))
    counts=Counter();examples=[]
    tags=['NetIncomeLoss','ProfitLoss','NetCashProvidedByUsedInOperatingActivities','NetCashProvidedByUsedInOperatingActivitiesContinuingOperations']
    for s in sources:
        raw=json.loads((ROOT/s['path']).read_bytes())
        for tag in tags:
            for p in raw.get('facts',{}).get('us-gaap',{}).get(tag,{}).get('units',{}).get('USD',[]):
                if p.get('form') not in {'10-Q','10-Q/A'} or not p.get('start') or not p.get('end') or p.get('filed','')>='2022-01-01':continue
                n=(date.fromisoformat(p['end'])-date.fromisoformat(p['start'])).days+1
                bucket='quarter_length_75_110' if 75<=n<=110 else 'YTD_150_210' if 150<=n<=210 else 'YTD_240_300' if 240<=n<=300 else 'other'
                counts[(tag,bucket)]+=1
                if len(examples)<30 and bucket.startswith('YTD'):examples.append(dict(cik=s['cik'],tag=tag,days=n,start=p['start'],end=p['end'],filed=p.get('filed'),accession=p.get('accn')))
    audit=dict(status='duration_and_YTD_audit_only_not_quarter_feature_admission',counts=[dict(tag=t,duration_bucket=b,raw_observations=n) for (t,b),n in sorted(counts.items())],examples=examples,quarter_features_released=False,rule='Never call a 6/9-month YTD fact a single quarter. Same-vintage subtraction and fiscal-quarter continuity remain required before quarterly feature admission.')
    (report/'quarterly_YTD_audit.json').write_text(json.dumps(audit,indent=2)+'\n',encoding='utf8')
    paths=list((ROOT/'data/first_research_us/fundamental_inputs/raw_sec/submissions').glob('CIK*.json'))+list((ROOT/'data/release_v1/identity/source_submissions_new').glob('CIK*.json'))
    rows=[]
    for p in paths:
        if not p.stem[3:].isdigit():continue
        try:r=json.loads(p.read_bytes())
        except Exception:continue
        if r.get('sic'):rows.append(dict(cik=str(r.get('cik',p.stem[3:])).zfill(10),current_sic=str(r['sic']),description=r.get('sicDescription'),source_path=p.relative_to(ROOT).as_posix(),historical_valid_from=None,predictor_allowed=False,reason='Current submission metadata has no proven historical SIC validity interval'))
    pd.DataFrame(rows).to_csv(report/'current_SIC_quarantine.csv',index=False)
    print(json.dumps(dict(quarter_duration_observations=sum(counts.values()),quarantined_SIC_rows=len(rows))))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--build-id',default='issuer_layer_v5');main(p.parse_args().build_id)
