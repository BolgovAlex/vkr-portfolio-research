"""Compare one frozen half blend of joint basket-variance forecasts."""

from argparse import ArgumentParser
from hashlib import sha256
from itertools import islice
import json
from math import log
from pathlib import Path
from random import Random
from statistics import mean


HERE = Path(__file__).resolve().parent
PARENTS = ('directional_ewma', 'equal_window')
CANDIDATE = 'joint_half'


def load(path, expected=None):
    raw = path.read_bytes()
    if expected is not None:
        assert sha256(raw).hexdigest() == expected, path
    return json.loads(raw)


def qlike(actual, forecast):
    relative = actual / forecast
    return relative - log(relative) - 1.


def score(previous):
    rows = []
    for row in previous['months']:
        if row['status'] != 'scored':
            continue
        current = row['forecasts']
        realized = row['realized_second_moment']
        losses = {name: qlike(realized, forecast) for name, forecast in current.items()}
        assert all(abs(losses[k] - row['qlike'][k]) <= 1e-12 for k in losses)
        mixture = mean(current[k] for k in PARENTS)
        losses[CANDIDATE] = qlike(realized, mixture)
        rows.append({'date': row['date'], 'joint_half_forecast': mixture,
                     'signal_recent_to_flat_ratio': current[PARENTS[0]] / current[PARENTS[1]],
                     'losses': losses})
    assert len(rows) == 178 and list(dict.fromkeys(r['date'] for r in rows)) == sorted(r['date'] for r in rows)
    return rows


def summaries(rows):
    losses = {name: mean(row['losses'][name] for row in rows) for name in rows[0]['losses']}
    diff = {name: losses[CANDIDATE] - losses[name] for name in PARENTS}
    return {'dates': len(rows), 'mean_qlike': losses, 'paired_mix_minus_parent': diff,
            'relative_gain_vs_parent': {name: -delta / losses[name] for name, delta in diff.items()},
            'wins_mix_vs_parent': {name: sum(r['losses'][CANDIDATE] < r['losses'][name] for r in rows)
                                   for name in PARENTS}}


def month_ordinal(value):
    return int(value[:4]) * 12 + int(value[5:7]) - 1


def quantile(values, probability):
    values = sorted(values)
    position = probability * (len(values) - 1)
    start = int(position)
    return values[start] + (position - start) * (values[start + 1] - values[start])


def block_intervals(rows, first, last):
    origin, finish = month_ordinal(first), month_ordinal(last)
    count = finish - origin + 1
    calendar = [None] * count
    for row in rows:
        position = month_ordinal(row['date']) - origin
        assert 0 <= position < count and calendar[position] is None
        calendar[position] = tuple(row['losses'][CANDIDATE] - row['losses'][p] for p in PARENTS)
    rng = Random(4201)
    draws = {name: [] for name in PARENTS}
    width = 6
    for _ in range(4000):
        starts = [rng.randrange(count) for _ in range((count + width - 1) // width)]
        sample = islice((calendar[(i + j) % count] for i in starts for j in range(width)), count)
        observed = [pair for pair in sample if pair is not None]
        for name, values in zip(PARENTS, zip(*observed, strict=True), strict=True):
            draws[name].append(mean(values))
    return {'calendar_months': count, 'unobserved': count - len(rows), 'draws': 4000,
            'mix_minus_parent_95pct_descriptive': {name: [quantile(draws[name], p) for p in (.025, .975)]
                                                    for name in PARENTS}}


def run(h37):
    protocol = load(HERE / 'protocol.json')
    sources = protocol['locked_h37_artifacts']
    parent = load(h37 / 'protocol.json', sources['protocol.json'])
    previous = load(h37 / 'result.json', sources['result.json'])
    rows = score(previous)
    spec = parent['windows']
    cut = spec['split']
    full = {'all': summaries(rows), 'early': summaries([r for r in rows if r['date'] < cut]),
            'late': summaries([r for r in rows if r['date'] >= cut])}
    regimes = {
        'recent_lower': [r for r in rows if r['signal_recent_to_flat_ratio'] < .8],
        'near': [r for r in rows if .8 <= r['signal_recent_to_flat_ratio'] <= 1.25],
        'recent_higher': [r for r in rows if r['signal_recent_to_flat_ratio'] > 1.25],
    }
    by_year = {year: summaries([r for r in rows if not r['date'].startswith(year)])['paired_mix_minus_parent'][PARENTS[0]]
               for year in sorted({r['date'][:4] for r in rows})}
    passed = (min(full['all']['relative_gain_vs_parent'].values()) >= .05
              and max(full['early']['paired_mix_minus_parent'].values()) <= 0
              and max(full['late']['paired_mix_minus_parent'].values()) <= 0
              and max(by_year.values()) < 0)
    return {'id': protocol['id'], 'source_sha256': sha256(Path(__file__).read_bytes()).hexdigest(),
            'protocol_sha256': sha256((HERE / 'protocol.json').read_bytes()).hexdigest(),
            'summaries': full, 'signal_states': {name: summaries(items) if items else {'dates': 0}
                                                for name, items in regimes.items()},
            'paired_block': block_intervals(rows, spec['first_month'], spec['last_available']),
            'leave_one_calendar_year_out_mix_minus_ewma': by_year, 'provisional_advance': passed,
            'rows': rows}


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--h37-folder', required=True, type=Path)
    p.add_argument('--check', action='store_true')
    args = p.parse_args()
    result = run(args.h37_folder)
    target = HERE / 'result.json'
    if args.check:
        assert load(target) == result
    else:
        target.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(json.dumps({k: v for k, v in result.items() if k != 'rows'}))


if __name__ == '__main__':
    main()
