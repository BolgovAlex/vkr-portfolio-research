"""Parallel checkpoints and exact common-path reuse for the frozen 12-name M05 pilot."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from gzip import decompress
from hashlib import sha256
import json
from multiprocessing import get_context
from pathlib import Path
from tempfile import NamedTemporaryFile
from unittest.mock import patch

import numpy as np

from tools.s09 import m05_joint_tape as market
from tools.s09 import m05_policy_year as annual
from tools.s09.m05_policy_year_report import encode_archive
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/completion/m05_policy_year_scale'
PROTOCOL = OUT / 'protocol.json'
VALIDATION_CHUNK = 256
_WORKER = None


class SharedGateDraws:
    """Cache the original full-roster draws separately for every path and signal."""

    def __init__(self):
        self.samples = {}

    def evaluate(self, names, history, law, covariance, states, profile, config, seed):
        gate = annual.gate
        block, days = config['block_sessions'], config['sessions_per_year']
        count = config['evaluation_paths']
        weights = {label: gate.array_weights(names, row['weights']) for label, row in states.items()}
        modeled = {label: value for label, value in weights.items() if value is not None and value.any()}
        out = {}
        if modeled:
            key = id(history), id(law), seed, block, days, count
            if key not in self.samples:
                chunks = []
                for index, left in enumerate(range(0, count, VALIDATION_CHUNK)):
                    size = min(VALIDATION_CHUNK, count - left)
                    sample, _ = gate.replay.s06_paths.path_factors(history, law, block, days // block,
                                                                  size, seed + index)
                    sample -= 1.
                    chunks.append(sample)
                self.samples[key] = chunks
            matrix = np.column_stack(list(modeled.values()))
            live = matrix.any(axis=1)
            moves = np.concatenate([
                (sample if live.all() else np.ascontiguousarray(sample[..., live])) @ matrix[live]
                for sample in self.samples[key]
            ])
            for index, (label, vector) in enumerate(modeled.items()):
                out[label] = gate.risk_stats(moves[:, :, index], vector, covariance, profile)
        flat = np.zeros((count, days))
        for label, vector in weights.items():
            if vector is None:
                out[label] = {'missing_held_history': sorted(states[label]['weights'].keys() - set(names))}
            elif not vector.any():
                out[label] = gate.risk_stats(flat, vector, covariance, profile)
        return out


def cached_play_path(*args, **kwargs):
    evaluator = SharedGateDraws()
    with patch.object(annual.development, 'active_independent_assess', evaluator.evaluate):
        return annual.play_path(*args, **kwargs)


def context():
    protocol = load_json(annual.PROTOCOL)
    plan = load_json(PROTOCOL)
    source = market.load()
    extra = max([protocol['settlement_sessions'], *(event.pay_lag for event in source.events)])
    dates = annual.exchange_dates(source.origin, protocol['horizon'], extra)
    return plan, source, (dates, protocol, *annual.execution_settings(protocol))


def commitments(plan, source, protocol, width):
    # Draw the full frozen maximum once, then use its deterministic prefixes.
    if width not in plan['block_widths'] or protocol['horizon'] % width:
        raise ValueError(f'unsupported block length {width}')
    choices = source.block_starts(width)
    total = max(plan['path_counts'])
    groups = [
        np.random.default_rng(seed + width).choice(choices, size=((total + 1) // 2, protocol['horizon'] // width))
        for seed in plan['independent_series_seeds']
    ]
    assert len(groups) == 2 and len(set(plan['independent_series_seeds'])) == 2
    return [{'index': index, 'width': width, 'series': index % 2, 'series_index': index // 2,
             'starts': [int(value) for value in groups[index % 2][index // 2]]}
            for index in range(total)]


def experiment_receipt(plan, source, width):
    # The original pilot receipt pins exact source files and active protocols.
    base_report = load_json(annual.OUT / 'summary.json')
    receipts = {row['path']: row for row in [
        *base_report['receipts'], *source.receipts, file_info(PROTOCOL), file_info(Path(__file__)),
    ]}
    for row in receipts.values():
        assert file_info(ROOT / row['path']) == row
    payload = {'id': plan['id'], 'width': width, 'source_support': len(source.block_starts(width)),
               'receipts': list(receipts.values())}
    fingerprint = sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {**payload, 'fingerprint': fingerprint}


def initialize_worker():
    global _WORKER
    _, source, args = context()
    _WORKER = source, args


def run_task(task, fingerprint, destination, *, cached):
    source, args = _WORKER
    dates = args[0]
    scenario = annual.draw_scenario(source, task['starts'], task['width'], dates)
    replay = cached_play_path if cached else annual.play_path
    profiles = replay(source, scenario, *args)
    report = {'experiment': fingerprint, 'task': task, 'profiles': profiles}
    payload = encode_archive((json.dumps(report, indent=2, allow_nan=False) + '\n').encode())
    target = destination / f"path_{task['index']:04}.json.gz"
    with NamedTemporaryFile(dir=destination, prefix='.pending-', delete=False) as stream:
        stream.write(payload)
        part = Path(stream.name)
    part.replace(target)
    return task['index']


def checkpoint(path, task, fingerprint):
    row = json.loads(decompress(path.read_bytes()))
    if row['task'] != task or row['experiment'] != fingerprint:
        raise ValueError(f'checkpoint belongs to a different frozen experiment: {path}')
    return row


def aggregate(paths, protocol, config, settings):
    samples = {'pooled': paths, **{
        f"series_{index}": [row for row in paths if row['task']['series'] == index]
        for index in (0, 1)
    }}
    return {
        name: {'years': len(rows), 'profiles': annual.report_sample(rows, protocol, config,
                                                                   float(settings['initial_capital_usd']))}
        for name, rows in samples.items() if rows
    }


def run(destination, width, count, workers, *, cached=True):
    plan, source, args = context()
    protocol, settings, config = args[1:4]
    if count not in plan['path_counts'] or not 1 <= workers <= plan['maximum_workers']:
        raise ValueError('use a declared path count and worker budget')
    tasks = commitments(plan, source, protocol, width)[:count]
    receipt = experiment_receipt(plan, source, width)
    destination.mkdir(parents=True, exist_ok=True)
    pending = []
    for task in tasks:
        path = destination / f"path_{task['index']:04}.json.gz"
        if path.exists():
            checkpoint(path, task, receipt['fingerprint'])
        else:
            pending.append(task)
    work = partial(run_task, fingerprint=receipt['fingerprint'], destination=destination, cached=cached)
    if pending:
        with ProcessPoolExecutor(max_workers=workers, mp_context=get_context('spawn'),
                                 initializer=initialize_worker) as pool:
            for index in pool.map(work, pending):
                print(f'{index + 1}/{count}: annual ledger checkpoint', flush=True)
    rows = [checkpoint(destination / f"path_{task['index']:04}.json.gz", task, receipt['fingerprint']) for task in tasks]
    statistics = aggregate(rows, protocol, config, settings)
    result = {'scope': plan['scope'], 'completed_tasks': len(rows), 'statistics': statistics, **receipt,
              'checkpoint_receipts': [
                  {'path': path.name, 'sha256': sha256(path.read_bytes()).hexdigest()}
                  for task in tasks if (path := destination / f"path_{task['index']:04}.json.gz").is_file()
              ]}
    (destination / f'summary_{count}.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--count', type=int, default=59)
    parser.add_argument('--width', type=int, default=21)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--original-projection', action='store_true')
    args = parser.parse_args()
    run(args.destination, args.width, args.count, args.workers, cached=not args.original_projection)


if __name__ == '__main__':
    main()
