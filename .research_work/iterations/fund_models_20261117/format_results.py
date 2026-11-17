"""Display saved fixed-run results and record observed execution; no refitting."""
from pathlib import Path
import json,hashlib,csv
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/fund_models_20261117'
RUN=ROOT/'runs/fund_models_20261117/run01'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
summary=json.loads((RUN/'summary.json').read_text(encoding='utf8'))
manifest=json.loads((RUN/'run_manifest.json').read_text(encoding='utf8'))
receipt={
 'command_exact':'& .research_work/first_research_env/Scripts/python.exe .research_work/iterations/fund_models_20261117/study.py --mode run --expected-config-sha256 91f8b043996521fd686c22a7fa47e5ae0974c185b862fd100ffc7cc9391979e8 --run-id run01',
 'working_directory':str(ROOT),'exec_session_id':62891,'initial_exec_chunk':'832978','completion_chunk':'f1bad1','exit_code_observed':0,
 'stdout_observed_fields':{'status':'completed','fits':40,'run':str(RUN)},
 'capture_basis':'Structured transcription of completed write_stdin tool result. Initial yield had no output; no continuous console log was captured.',
 'freeze_commit_before_fit':'e09bc36','started_at':manifest['started_at'],'ended_at':manifest['ended_at'],
 'code_sha256':manifest['code_sha256'],'config_sha256':manifest['config_sha256'],
 'training_log':'runs/fund_models_20261117/run01/attempts.jsonl'}
(OUT/'execution_receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
current=pd.read_csv(RUN/'predictions.csv.gz');previous=pd.read_csv(ROOT/'research/first_research/runs/forecast_pilot_20261117_r2_01/evaluation_predictions.csv.gz')
keys=['instrument_id','signal_date']
assert not current.duplicated(keys).any() and not previous.duplicated(keys).any()
paired=current.merge(previous,on=keys,validate='one_to_one',suffixes=('_new','_old'))
assert len(paired)==len(current)==len(previous)
checks={}
for a,b in [('pred_ridge_market','pred_ridge'),('pred_hgb_market','pred_hgb'),('pred_historical_new','pred_historical_old'),('pred_zero_new','pred_zero_old')]:
 diff=float(np.max(np.abs(paired[a]-paired[b])))
 assert diff<1e-10,(a,diff)
 checks[a]={'maximum_absolute_difference':diff,'rows':len(paired)}
(OUT/'baseline_reproduction.json').write_text(json.dumps({'status':'passed','comparison':'Same keys and market-only model/control predictions as saved previous broad run; no fits in this verification','checks':checks},indent=2)+'\n',encoding='utf8')
rows=[{'model':k,**v} for k,v in summary['metrics'].items()]
pd.DataFrame(rows).to_csv(OUT/'scores.csv',index=False)
pd.DataFrame(summary['paired_contrasts']).to_csv(OUT/'paired_contrasts.csv',index=False)
print(json.dumps({'status':'saved_display_and_execution_receipt','baseline_reproduction':checks,'fit_count':summary['fits']}))
