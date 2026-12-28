"""Common chronological input and run contract for the S05 v1 experiment."""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import platform
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RESEARCH = ROOT / 'research/studies/model_v1'
KEYS = ['security_id', 'source_symbol', 'signal_date']
PROTOCOL = RESEARCH / 'protocol.json'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False, default=str) + '\n', encoding='utf8')


def key_hash(frame):
    return hashlib.sha256(frame[KEYS].sort_values(KEYS).to_csv(index=False,lineterminator='\n').encode()).hexdigest()


@dataclass
class Context:
    config: dict
    panel: pd.DataFrame
    predictors: list
    schedule: list
    hashes: dict


@dataclass
class Fold:
    train: pd.DataFrame
    predict: pd.DataFrame
    audit: dict


@dataclass
class Preprocessor:
    predictors: list
    state: dict

    def transform(self, frame):
        x = frame[self.predictors].to_numpy(dtype=float)
        x = np.where(np.isnan(x), self.state['median'], x)
        x = np.clip(x, self.state['clip_low'], self.state['clip_high'])
        result = (x - self.state['center']) / self.state['scale']
        if not np.isfinite(result).all():
            raise ValueError('Non-finite transformed predictors')
        return result


def load_context():
    config = read(PROTOCOL)
    manifest = read(ROOT / config['inputs'][0])
    entries = {row['path']: row['sha256'] for row in manifest['files']}
    hashes = {name: sha(ROOT / name) for name in config['inputs']}
    for name in config['inputs'][1:]:
        if hashes[name] != entries[name]:
            raise ValueError(f'Input differs from v1 release: {name}')
    features = pd.read_parquet(ROOT / config['inputs'][1])
    labels = pd.read_parquet(ROOT / config['inputs'][2])
    predictors = read(ROOT / config['inputs'][3])['predictor_allowlist']
    if features.columns.tolist() != KEYS + predictors:
        raise ValueError('Unexpected predictor columns')
    labels = labels[KEYS + [config['target'], 'label_observed', 'label_end_date', 'label_available_at_utc']]
    panel = features.merge(labels, on=KEYS, how='outer', validate='one_to_one', indicator=True)
    if not panel['_merge'].eq('both').all():
        raise ValueError('Release feature/label keys do not match')
    panel = panel.drop(columns='_merge').rename(columns={config['target']: 'y'})
    if not panel.label_observed.eq(panel.y.notna()).all():
        raise ValueError('Mismatch between observed flag and label')
    calendar = pd.read_csv(ROOT / config['inputs'][4], dtype=str)
    dates = calendar.set_index('session_date')['monthly_signal_at_utc']
    panel['signal_at_utc'] = panel.signal_date.map(dates)
    if panel.signal_at_utc.isna().any() or not panel.signal_date.le('2021-12-31').all():
        raise ValueError('Signal outside v1 calendar')
    spec = config['calendar']
    schedule = [
        {'year': year, 'fit_at': f"{calendar.loc[calendar.month.eq(str(year)+'-01'),'session_date'].item()}T{spec['fit_time_utc']}+00:00"}
        for year in range(spec['oof_start'], spec['end'] + 1)
    ]
    panel = panel.sort_values(['signal_date','security_id','source_symbol']).reset_index(drop=True)
    return Context(config, panel, predictors, schedule, hashes)


def training_prefix(panel, fit_at):
    boundary = pd.Timestamp(fit_at)
    return panel.loc[
        panel.label_observed
        & (pd.to_datetime(panel.signal_at_utc, utc=True) < boundary)
        & (pd.to_datetime(panel.label_end_date, utc=True) < boundary)
        & (pd.to_datetime(panel.label_available_at_utc, utc=True) < boundary)
    ].copy()


def make_fold(ctx, year):
    fit_at = next(row['fit_at'] for row in ctx.schedule if row['year'] == year)
    train = training_prefix(ctx.panel, fit_at)
    predict = ctx.panel.loc[ctx.panel.signal_date.str[:4].eq(str(year)), KEYS + ['signal_at_utc'] + ctx.predictors].copy()
    if train.empty or predict.empty or not predict.signal_at_utc.gt(fit_at).all():
        raise ValueError(f'Invalid temporal fold {year}')
    cross = set(train.signal_date) & set(predict.signal_date)
    if cross:
        raise ValueError(f'Train and forecast dates overlap: {cross}')
    audit = {
        'year': year, 'base_fit_at_utc': fit_at,
        'training_rows': len(train), 'training_dates': int(train.signal_date.nunique()),
        'train_signal_first': str(train.signal_date.min()), 'train_signal_last': str(train.signal_date.max()),
        'train_label_available_max_at_utc': pd.to_datetime(train.label_available_at_utc, utc=True).max().isoformat(),
        'train_label_end_max_date': str(train.label_end_date.max()),
        'training_key_sha256': key_hash(train), 'forecast_key_sha256': key_hash(predict),
        'prediction_rows': len(predict), 'prediction_dates': int(predict.signal_date.nunique())
    }
    return Fold(train,predict,audit)


def date_weights(frame):
    date_size = frame.groupby('signal_date').signal_date.transform('size').to_numpy(dtype=float)
    return len(frame) / (frame.signal_date.nunique() * date_size)


def prep(train, predictors):
    x = train[predictors].to_numpy(dtype=float)
    bounds = np.array([
        np.quantile(col[np.isfinite(col)], [.005,.5,.995]) if np.isfinite(col).any() else [0.,0.,0.]
        for col in x.T
    ])
    low, median, high = bounds.T
    clipped = np.clip(np.where(np.isnan(x), median, x), low, high)
    weights = date_weights(train)
    center = np.average(clipped,axis=0,weights=weights)
    scale = np.sqrt(np.average((clipped-center)**2,axis=0,weights=weights))
    return Preprocessor(list(predictors), {
        'predictors': list(predictors), 'clip_low': low.tolist(),'median': median.tolist(),
        'clip_high': high.tolist(),'center': center.tolist(),'scale': np.where(scale>1e-12,scale,1.).tolist(),
        'missing_train_counts': dict(zip(predictors,np.isnan(x).sum(axis=0).tolist())),
        'entirely_missing_train': [name for name,col in zip(predictors,x.T) if np.isnan(col).all()]
    })


def check_freeze(ctx):
    frozen = read(RESEARCH / 'prefit_freeze.json')
    if frozen['protocol_sha256'] != sha(PROTOCOL) or frozen['inputs'] != ctx.hashes:
        raise ValueError('Protocol or release input differs from the prefit freeze')
    for name, expected in frozen['core_code'].items():
        if sha(ROOT/name) != expected:
            raise ValueError(f'Frozen code differs: {name}')
    return frozen


def start_run(ctx, lane):
    frozen = check_freeze(ctx)
    parent = ROOT / 'runs/model_v1' / lane
    parent.mkdir(parents=True, exist_ok=True)
    for number in range(1,100):
        out = parent / f'run{number:02}'
        try:
            out.mkdir()
        except FileExistsError:
            continue
        break
    else:
        raise RuntimeError('Attempt numbering exhausted')
    dump(out/'run.json', {
        'run_id': f'{lane}/{out.name}', 'status': 'started', 'question_id': ctx.config['id'],
        'reason_for_run': 'Prespecified v1 development comparison', 'stage': 'development',
        'protocol_id': ctx.config['id'], 'protocol_sha256': frozen['protocol_sha256'],
        'input_hashes': ctx.hashes, 'code_hashes': {p.name:sha(p) for p in sorted(Path(__file__).parent.glob('*.py'))},
        'seed': ctx.config['seed'], 'started_at': utc_now(), 'data_period': [2007,2021],
        'fit_label_cutoff': 'strictly prior to fold fit_at', 'configuration': ctx.config,
        'versions': {'python': platform.python_version(), **{name:sys.modules[name].__version__ for name in ['numpy','pandas','scipy','sklearn'] if name in sys.modules}},
        'errors': []
    })
    return out


def finish_run(out, ctx, details):
    record = read(out/'run.json')
    record.update(details)
    record.setdefault('status', 'complete')
    if record['status'] == 'started':
        record['status']='complete'
    record['ended_at']=utc_now()
    record['outputs']=[
        {'path':p.relative_to(out).as_posix(),'sha256':sha(p),'bytes':p.stat().st_size}
        for p in sorted(out.rglob('*')) if p.is_file() and p != out/'run.json'
    ]
    dump(out/'run.json',record)
