from pathlib import Path
import json,hashlib
from datetime import datetime,timezone
import pandas as pd
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/data_bottlenecks_20261117';DATA=ROOT/'data/iterations/data_bottlenecks_20261117'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
 q=pd.read_csv(OUT/'series_quality.csv');r=pd.read_csv(ROOT/'.research_work/sp500_intervals_received.csv').fillna('');classes=[]
 for x in q.to_dict('records'):
  t=x['ticker'];i=r[r.ticker==t];study=i[(i.start_date<='2021-12-31')&((i.end_date=='')|(i.end_date>'2007-01-01'))]
  end='2021-12-31' if (study.end_date=='').any() or (study.end_date>'2021-12-31').any() else study.end_date.max()
  if x['membership_daily_rows']==0:label='no_overlap_identity_or_history_mismatch'
  elif x['last_date']>='2021-12-31':label='snapshot_reaches_study_end'
  elif x['last_date']<end:label='snapshot_ends_before_registry_interval_end_not_verified_delisting'
  else:label='snapshot_reaches_or_passes_registry_exit'
  classes.append({'ticker':t,'panel_source':x['panel_source'],'first_source_date':x['first_date'],'last_source_date':x['last_date'],'membership_daily_rows':x['membership_daily_rows'],'registry_last_relevant_end':end,'cutoff_classification':label,'actual_delisting_confirmed':False,'rename_or_event_action_required':t in {'BHF','AIV','ANTM','ABC','PKI','WLTW','VIAC','FB','CTRA','ADCT'}})
 pd.DataFrame(classes).to_csv(OUT/'series_event_cutoffs.csv',index=False)
 # Preserve the one preparation failure: before-supported-window rows were not forced into a current alias.
 attempt={'status':'preparation_check_failed_then_corrected','error':'Alias lookup had no supported window for FB2012-05, before registry membership2013-12.','correction':'Rows before a supported symbol window now explicitly unresolved; never forced to the current ticker or dropped by future outcome.','research_estimator_fits':0}
 (OUT/'execution_attempts.jsonl').write_text(json.dumps(attempt)+'\n',encoding='utf8')
 verify=json.loads((OUT/'verification.json').read_text(encoding='utf8'));assert verify['status']=='passed'
 candidates=list(OUT.iterdir())+list(DATA.rglob('*'))+list(Path(__file__).parent.glob('*.py'))
 files=sorted({p for p in candidates if p.is_file() and p.name!='delivery_manifest.json'})
 manifest={'created_at':datetime.now(timezone.utc).isoformat(),'scope':'S02/S04 bounded historical data diagnosis, no modeling or full nominal/security admission','files':[{'path':p.relative_to(ROOT).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)} for p in files]}
 (OUT/'delivery_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
 print(json.dumps({'status':'delivery_ready','files':len(files),'bytes':sum(x['bytes'] for x in manifest['files'])}))


if __name__=='__main__':main()
