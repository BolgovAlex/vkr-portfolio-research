"""Apply the frozen independent cap-selection and validation samples to the exact books."""

from argparse import ArgumentParser
from collections import Counter
import gzip
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from tools.s08.risk import RiskConfig, summarize_paths


HERE = Path(__file__).resolve().parent
SETTINGS = HERE.parents[2] / 'path_allocation/protocol.json'


def archive(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def summary(outcomes, sample, config):
    chosen = [outcomes[position] for position in sample]
    failures = Counter(position for position in sample if not outcomes[position]['complete'])
    if failures:
        return {'status': 'not_evaluable_with_stopped_paths', 'draws': len(sample),
                'incomplete': sum(failures.values()), 'incomplete_by_atom': dict(sorted(failures.items()))}
    paths = [[float(row['nav_usd']) for row in record['trace']['daily_common']] for record in chosen]
    result = summarize_paths(paths, config).to_dict()
    assert result['n_paths'] == len(sample)
    upper = result['quantile_upper_one_sided']
    return {'status': 'assessed', 'incomplete': 0,
            'point_limit_met': result['empirical_var'] <= config.loss_limit,
            'upper_limit_met': isinstance(upper, (int, float)) and upper <= config.loss_limit,
            'two_sided_precision_within_five_pp': isinstance(result['quantile_ci_width'], (int, float))
            and result['quantile_ci_width'] <= .05 * config.capital,
            **result}


def exact_law(outcomes, config):
    result = summary(outcomes, range(len(outcomes)), config)
    if result['status'] != 'assessed':
        return result
    return {
        key: value for key, value in result.items()
        if not key.startswith('quantile_') and key not in ('upper_limit_met', 'two_sided_precision_within_five_pp')
    }


def run():
    plan = json.loads((HERE / 'protocol.json').read_text())
    profiles = json.loads(SETTINGS.read_text())['profiles']
    filepaths = [HERE / f'{donor}.json.gz' for donor in plan['donors']]
    runs = [archive(path) for path in filepaths]
    atoms = [(run['base_close'], scenario) for run in runs for scenario in plan['paths']]
    assert len(atoms) == len(set(atoms)) == 6
    assert all(run['protocol'] == plan['id'] and run['within_budget'] for run in runs)
    count = len(atoms)
    draws = {}
    for part in ('selection', 'validation'):
        setup = plan[part]
        draws[part] = np.random.default_rng(setup['seed']).integers(count, size=setup['draws']).tolist()
    assert plan['selection']['seed'] != plan['validation']['seed']
    for sample in draws.values():
        assert set(sample) == set(range(count))
    report = {
        'protocol': plan['id'], 'atoms_in_index_order': atoms,
        'draws': draws, 'draw_counts': {part: dict(sorted(Counter(value).items())) for part, value in draws.items()},
        'independent_validation_does_not_create_new_market_atoms': True,
        'archive_sha256': {path.name: sha256(path.read_bytes()).hexdigest() for path in filepaths},
        'runtime': {run['base_close']: run['elapsed_seconds'] for run in runs},
        'results': {},
    }
    for profile_name in plan['profiles']:
        profile = profiles[profile_name]
        capital = 100_000
        config = RiskConfig(capital, plan['horizon_sessions'], profile['var_confidence'],
                            profile['annual_loss_limit'] * capital)
        for method in plan['methods']:
            options, books, receipts = {}, {}, {}
            for cap in plan['caps']:
                records = [run['outcomes'][f'{scenario}/{cap}/{profile_name}/{method}']
                           for run in runs for scenario in plan['paths']]
                books[cap] = records
                receipts[cap] = [{'complete': row['complete'], 'loss_usd': row['terminal_loss_usd'],
                                  'reconciled_marks': row['reconciled_marks'], 'stop': row['trace']['stop'],
                                  'fees_usd': row['trace']['fees_on_common_dates_usd'],
                                  'refusals': row['trace']['execution_refusals_full_trace']} for row in records]
                options[cap] = summary(records, draws['selection'], config)
            eligible = [cap for cap, record in options.items() if record.get('point_limit_met')]
            selected = max(eligible, default=None)
            checked = None if selected is None else summary(books[selected], draws['validation'], config)
            if selected is None:
                status = 'no_cap_selected_on_frozen_grid'
            elif checked['status'] != 'assessed':
                status = 'validation_stopped'
            elif checked['upper_limit_met']:
                status = 'upper_limit_met_under_frozen_conditional_law'
            else:
                status = 'upper_limit_not_met_in_independent_validation'
            report['results'][f'{profile_name}/{method}'] = {
                'annual_confidence': config.alpha, 'loss_limit_usd': config.loss_limit,
                'atom_outcomes': receipts,
                'exact_equal_atom_law': {cap: exact_law(records, config) for cap, records in books.items()},
                'selection': options, 'selected_cap': selected, 'independent_validation': checked,
                'conditional_limit_status': status,
            }
    return report


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    report = run()
    output = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    target = HERE / 'summary.json'
    if args.check:
        assert target.read_text(encoding='utf-8') == output
    else:
        target.write_text(output, encoding='utf-8')
    for method, row in report['results'].items():
        print(method, row['selected_cap'], row['conditional_limit_status'])


if __name__ == '__main__':
    main()
