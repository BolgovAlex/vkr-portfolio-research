"""V1 signal-date features, completed-target folds, and frozen run provenance."""
from dataclasses import dataclass
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'tools/model_v1'))
from common import KEYS, Fold, date_weights, dump, key_hash, load_context, read, sha, training_prefix, utc_now

REPORT = ROOT/'research/studies/level_selection'
RUNS = ROOT/'runs/level_selection'
PROTOCOL = REPORT/'protocol.json'
CFO = 'operating_cashflow_total_to_assets_end'
MEDIANS = {'market_mom21':'momentum_21','market_mom63':'momentum_63',
           'market_vol63':'volatility_63_annualized'}
ASOF_FIELDS = ['rev','cfo','cfo_observed',*MEDIANS]


@dataclass
class Context:
    config: dict
    panel: pd.DataFrame
    schedule: list
    predictors: list
    inputs: dict


def center(values, dates):
    vector = pd.Series(np.asarray(values,dtype=float))
    return (vector - vector.groupby(np.asarray(dates)).transform('mean')).to_numpy()


def add_features(frame):
    result=frame.copy()
    grouping=result.groupby('signal_date')
    for alias,column in MEDIANS.items():
        result[alias]=grouping[column].transform('median')
    momentum=grouping['momentum_21']
    result['rev']=-((momentum.rank(method='average')-.5)/momentum.transform('count')-.5)
    cash=grouping[CFO]
    result['cfo_observed']=result[CFO].notna()
    result['cfo']=((cash.rank(method='average')-.5)/cash.transform('count')-.5).fillna(0.)
    market_matrix=result[['rev','cfo',*MEDIANS]].to_numpy()
    if not np.isfinite(market_matrix).all():
        raise ValueError('Missing as-of market inputs')
    return result


def context():
    previous=load_context()
    config=read(PROTOCOL)
    years=config['calendar']
    schedule=[entry for entry in previous.schedule if years['start']<=entry['year']<=years['end']]
    metadata=['tools/model_v1/common.py','research/studies/model_v1/protocol.json']
    inputs={**previous.hashes,**{k:sha(ROOT/k) for k in metadata}}
    return Context(config,add_features(previous.panel),schedule,previous.predictors,inputs)


def fold_for(ctx,year):
    boundary=next(entry['fit_at'] for entry in ctx.schedule if entry['year']==year)
    train=training_prefix(ctx.panel,boundary)
    fields=KEYS+['signal_at_utc']+ctx.predictors+ASOF_FIELDS
    prediction=ctx.panel.loc[ctx.panel.signal_date.str[:4].eq(str(year)),fields].copy()
    if set(train.signal_date) & set(prediction.signal_date) or not prediction.signal_at_utc.gt(boundary).all():
        raise ValueError('Overlapping temporal slices')
    train['y_centered']=center(train.y,train.signal_date)
    audit={'year':year,'fit_at':boundary,'rows':len(train),'dates':int(train.signal_date.nunique()),
           'last_train_signal':train.signal_date.max(),'last_label_end':train.label_end_date.max(),
           'last_label_available':pd.to_datetime(train.label_available_at_utc,utc=True).max().isoformat(),
           'train_keys_sha256':key_hash(train),'prediction_keys_sha256':key_hash(prediction),
           'prediction_rows':len(prediction)}
    return Fold(train,prediction,audit)


def check_freeze(ctx):
    freeze=read(REPORT/'prefit.json')
    if freeze['protocol_sha256']!=sha(PROTOCOL) or freeze['inputs']!=ctx.inputs:
        raise ValueError('Protocol or data hash mismatch')
    for name,expected in freeze['code'].items():
        if sha(ROOT/name)!=expected:
            raise ValueError(f'Frozen executable differs: {name}')
    return freeze


def start(ctx,lane):
    freeze=check_freeze(ctx)
    parent=RUNS/lane
    parent.mkdir(parents=True,exist_ok=True)
    for attempt in range(1,100):
        out=parent/f'run{attempt:02}'
        try:
            out.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise RuntimeError('Too many prior attempts')
    source=Path(__file__).parent
    dump(out/'run.json',{'id':ctx.config['id'],'stage':'development','status':'started','started_at':utc_now(),
                        'seed':ctx.config['seed'],'hashes':freeze,'lane':lane,
                        'code':{p.name:sha(p) for p in sorted(source.glob('*.py'))}})
    return out


def finish(out,details):
    current=read(out/'run.json')
    current.update(details)
    if current['status']=='started':
        current['status']='complete'
    current['ended_at']=utc_now()
    current['outputs']=[{'file':p.relative_to(out).as_posix(),'sha256':sha(p),'bytes':p.stat().st_size}
                        for p in sorted(out.rglob('*')) if p.is_file() and p.name!='run.json']
    dump(out/'run.json',current)


def freeze():
    ctx=context()
    dest=REPORT/'prefit.json'
    if dest.exists():
        raise FileExistsError(dest)
    sources=['shared.py','level.py','selection.py','probability.py']
    code={f'tools/level_selection/{name}':sha(ROOT/'tools/level_selection'/name) for name in sources}
    audit=[fold_for(ctx,entry['year']).audit for entry in ctx.schedule]
    dump(dest,{'id':ctx.config['id'],'frozen_at_utc':utc_now(),'fits_before_freeze':0,
               'protocol_sha256':sha(PROTOCOL),'inputs':ctx.inputs,'code':code,'folds':audit})
    print([(row['year'],row['dates'],row['prediction_rows']) for row in audit])


if __name__=='__main__':
    freeze()
