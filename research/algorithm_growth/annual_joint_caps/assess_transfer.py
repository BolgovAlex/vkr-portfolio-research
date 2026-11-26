"""Перенос допуска М05 по пересечению прошедших точек трех календарей."""

from argparse import ArgumentParser
from fractions import Fraction as Q
import gzip
from hashlib import sha256
import json
from pathlib import Path

from assess import HERE, evaluate, study_spec


TRANSFER = HERE / 'transfer' / 'protocol.json'


def intersect(passing):
    return sorted(set.intersection(*(set(points) for points in passing)))


def transfer_evidence(path_bytes, anchor_bytes, transfer):
    anchor, _ = study_spec()
    anchor_sha = sha256(anchor_bytes).hexdigest()
    if anchor_sha != transfer['anchor_paths_sha256']:
        raise ValueError('Изменился архив исходного календаря')
    reports = json.loads(gzip.decompress(path_bytes))
    assert set(reports) == transfer['calendars'].keys()
    calendars = {anchor['origin']: anchor['terminal'],
                 **{origin: spec['terminal'] for origin, spec in transfer['calendars'].items()}}
    dates = sorted(calendars)
    assert all(calendars[left] < right for left, right in zip(dates, dates[1:]))
    results = {}
    for origin, paths in [(anchor['origin'], json.loads(gzip.decompress(anchor_bytes))), *reports.items()]:
        plan, study_sha = study_spec(TRANSFER, origin) if origin in reports else (anchor, None)
        source_sha = sha256(path_bytes).hexdigest() if origin in reports else anchor_sha
        results[origin] = evaluate(paths, source_sha, plan, study_sha)
    reference = results[anchor['origin']]
    for result in results.values():
        for field in ('SPY', 'ledger_gate', 'development'):
            assert result['common']['source_sha256'][field] == reference['common']['source_sha256'][field]
        for mode, original in zip(result['market_modes'], reference['market_modes']):
            assert (mode['weight'], mode['terminal_gross']) == (original['weight'], original['terminal_gross'])

    methods = {}
    for profile in transfer['profiles']:
        for method in anchor['methods']:
            name = f'{profile}/{method}'
            by_origin = {origin: result['results'][name] for origin, result in results.items()}
            laws = {}
            for law in by_origin[anchor['origin']]:
                rows = {origin: table[law] for origin, table in by_origin.items()}
                passing = intersect(row['passing_cap_pct'] for row in rows.values())
                selected = max(passing, default=None)
                anchor_cap = rows[anchor['origin']]['selected_cap_pct']
                grid = {}
                for cap in anchor['ceiling_percent']:
                    points = {origin: row['grid'][str(cap)] for origin, row in rows.items()}
                    upper = max(Q(point['breach_upper']) for point in points.values())
                    grid[str(cap)] = {
                        'max_breach_upper': str(upper),
                        'max_unknown_mass': str(max(Q(point['unknown_mass']) for point in points.values())),
                    }
                fields = ('var_usd', 'mean_daily_realized_share', 'max_daily_realized_share',
                          'cross_only_after_haircut')
                laws[law] = {
                    'passing_by_origin': {origin: row['passing_cap_pct'] for origin, row in rows.items()},
                    'passing_cap_pct': passing, 'selected_cap_pct': selected,
                    'anchor_cap_pct': anchor_cap,
                    'anchor_cap_passes_by_origin': {origin: anchor_cap in row['passing_cap_pct']
                                                    for origin, row in rows.items()},
                    'selected_cap_details': {origin: {field: row['grid'][str(selected)][field]
                                                      for field in fields} for origin, row in rows.items()}
                                            if selected is not None else {},
                    'grid': grid,
                }
            passing_all = intersect(law['passing_cap_pct'] for law in laws.values())
            haircut = max(Q(h) for h in anchor['terminal_equity_haircuts'])
            endpoints = [f'base/h={haircut}', *(f'{family}/1/h={haircut}' for family in anchor['families'])]
            assert passing_all == intersect(laws[law]['passing_cap_pct'] for law in endpoints)
            methods[name] = {'laws': laws, 'all_laws_passing_cap_pct': passing_all}
    fields = ('accounts', 'incomplete_accounts', 'prefix_checks', 'common', 'market_modes')
    return {
        'transfer_paths_sha256': sha256(path_bytes).hexdigest(), 'anchor_paths_sha256': anchor_sha,
        'calendars': {origin: {field: result[field] for field in fields} for origin, result in results.items()},
        'methods': methods,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--assemble', type=Path)
    action.add_argument('--check', action='store_true')
    args = parser.parse_args()
    transfer = json.loads(TRANSFER.read_text())
    path = TRANSFER.parent / 'paths.json.gz'
    evidence = TRANSFER.parent / 'evidence.json'
    anchor_bytes = (HERE / 'paths.json.gz').read_bytes()
    if args.assemble:
        plan, _ = study_spec()
        reports = {origin: [json.loads((args.assemble / origin / f'regime-{n}.json').read_text())
                            for n in plan['regimes']] for origin in transfer['calendars']}
        encoded = gzip.compress((json.dumps(reports, separators=(',', ':'), ensure_ascii=False) + '\n').encode(),
                                mtime=0)
        calculated = transfer_evidence(encoded, anchor_bytes, transfer)
        path.write_bytes(encoded)
        evidence.write_text(json.dumps(calculated, indent=2, ensure_ascii=False) + '\n')
    else:
        calculated = transfer_evidence(path.read_bytes(), anchor_bytes, transfer)
        if calculated != json.loads(evidence.read_text()):
            raise SystemExit('Сохраненные результаты переноса не совпали')
    for method, table in calculated['methods'].items():
        print(method, table['all_laws_passing_cap_pct'])


if __name__ == '__main__':
    main()
