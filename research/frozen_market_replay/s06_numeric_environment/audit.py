"""Compare full S06 replays across matched Python and NumPy environments."""

from argparse import ArgumentParser
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
from subprocess import check_output
from zipfile import ZipFile

import numpy as np

from tools.repro.audit_s06_npz_packaging import HISTORICAL_SIZES, packed


HERE = Path(__file__).resolve().parent
ORIGINAL = HERE.parent / 'example_npz_availability.json'
RECEIPTS = ('research/stages/s06/scenarios/verification.json', 'research/stages/s06/paths/verification.json')
SCORES = 'research/stages/s06/scenarios/development_scores.csv'
RUNS = ('arm_accelerate', 'x86_accelerate', 'x86_openblas')
PAIRS = tuple(combinations(RUNS, 2))


def compare_members(left, right):
    with np.load(left, allow_pickle=False) as first, np.load(right, allow_pickle=False) as second:
        if first.files != second.files:
            raise ValueError('The archive member order differs')
        result = {}
        for name in first.files:
            a, b = first[name], second[name]
            if a.shape != b.shape or a.dtype != b.dtype:
                raise ValueError(f'Shape or dtype differs: {name}')
            member = {'shape': list(a.shape), 'dtype': str(a.dtype)}
            if a.dtype.kind == 'f':
                finite = np.isfinite(a)
                for classify in (np.isfinite, np.isnan, np.isposinf, np.isneginf):
                    np.testing.assert_array_equal(classify(a), classify(b))
                delta = np.abs(a[finite] - b[finite])
                member |= {'finite_values': int(finite.sum()), 'unequal_finite_values': int(np.count_nonzero(delta)),
                           'max_absolute_difference': float(delta.max(initial=0))}
            else:
                np.testing.assert_array_equal(a, b)
                member['equal'] = True
            result[name] = member
        return result


def repack(path, deflate, expected):
    native = path.read_bytes()
    with ZipFile(path) as source:
        members = [(item.filename, source.read(item)) for item in source.infolist()]
    windows = packed(members, 0, deflate)
    windows_hash = sha256(windows).hexdigest()
    return {'native_bytes': len(native), 'native_sha256': sha256(native).hexdigest(),
            'windows_zip_bytes': len(windows), 'windows_zip_sha256': windows_hash,
            'windows_zip_matches_original': windows_hash == expected}


def audit(roots, deflate):
    if check_output([deflate, '--version'], text=True).strip() != '1.3.1':
        raise ValueError('The archive check requires zlib 1.3.1')
    receipts = {label: [json.loads((repo / name).read_text()) for name in RECEIPTS]
                for label, repo in roots.items()}
    anchor = receipts[RUNS[0]]
    scores = (roots[RUNS[0]] / SCORES).read_bytes()
    expected_outputs = {}
    for label, pair in receipts.items():
        outputs = {row['path']: row['sha256'] for row in (*pair[0]['outputs'], pair[1]['output'])}
        if (any(a['inputs'] != b['inputs'] or a['code'] != b['code'] or b['reserved_outcomes_read']
                for a, b in zip(anchor, pair, strict=True))
                or (roots[label] / SCORES).read_bytes() != scores
                or outputs[SCORES] != sha256(scores).hexdigest()
                or pair[0]['selected'] != anchor[0]['selected']):
            raise ValueError(f'Frozen inputs, scenario scores or selected model differ: {label}')
        expected_outputs[label] = outputs

    quantiles = {}
    for left, right in PAIRS:
        values = []
        for a, b in zip(receipts[left][1]['checks'], receipts[right][1]['checks'], strict=True):
            if {k: v for k, v in a.items() if k != 'separate_seed_diagnostics'} != {
                    k: v for k, v in b.items() if k != 'separate_seed_diagnostics'}:
                raise ValueError('Path diagnostics have inconsistent origins or scopes')
            for s, t in zip(a['separate_seed_diagnostics'], b['separate_seed_diagnostics'], strict=True):
                if s['seed'] != t['seed']:
                    raise ValueError('Path seeds differ')
                values.extend(abs(u - v) for u, v in zip(s['example_basket_terminal_return_quantiles'],
                                                          t['example_basket_terminal_return_quantiles'], strict=True))
        quantiles[f'{left}_to_{right}'] = {'compared_quantiles': len(values),
                                          'max_absolute_difference': max(values)}

    exact_references = json.loads(ORIGINAL.read_text())['paths']
    examples = {}
    for reference in exact_references:
        path = reference['path']
        original_sha = reference['expected_archived_sha256']
        archives = {label: repack(repo / path, deflate, original_sha) for label, repo in roots.items()}
        if any(row['native_sha256'] != expected_outputs[label][path] for label, row in archives.items()):
            raise ValueError(f'Replay output differs from its receipt: {path}')
        if archives[RUNS[0]]['native_sha256'] != reference['matching_repeated_sha256']:
            raise ValueError(f'Native ARM control does not match the prior accepted replay: {path}')
        examples[path] = {'original_bytes': HISTORICAL_SIZES[path], 'original_sha256': original_sha,
                          'archives': archives,
                          'run_comparisons': {f'{a}_to_{b}': compare_members(roots[a] / path, roots[b] / path)
                                              for a, b in PAIRS}}
    return {'frozen_legacy_evidence_sha256': sha256(ORIGINAL.read_bytes()).hexdigest(),
            'development_score_rows_identical': len(scores.splitlines()) - 1, 'selected': anchor[0]['selected'],
            'path_diagnostic_quantiles': quantiles, 'examples': examples}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in RUNS:
        parser.add_argument(f'--{name.replace("_", "-")}', required=True, type=Path)
    parser.add_argument('--deflate', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    data = audit({name: getattr(args, name) for name in RUNS}, args.deflate.resolve())
    output = HERE / 'result.json'
    rendered = json.dumps(data, indent=2) + '\n'
    if args.check:
        if output.read_text() != rendered:
            raise SystemExit('The numeric environment comparison differs from the saved result')
    else:
        output.write_text(rendered)
    print(data['development_score_rows_identical'], data['selected'], data['path_diagnostic_quantiles'])


if __name__ == '__main__':
    main()
