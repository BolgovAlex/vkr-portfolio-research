"""Run the four prespecified S01 fee sensitivities on M03 development."""

from argparse import ArgumentParser
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
from pathlib import Path

from tools.s09 import m03_fee_sensitivity as fees
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m03_fee_grid'
PROTOCOL = OUT / 'protocol.json'
RATES = (0, 5, 25, 50)


def run_rate(rate):
    plan, inference = fees.require_protocol()
    assert rate in RATES and rate in plan['fee_variants_not_run']
    plan = {**plan, 'rerun_bps_per_side': rate}
    baseline = fees.metrics.read_archive(fees.HOLDING_ARCHIVE)
    print(f'{rate} bps: starting', flush=True)
    result = fees.run_pair(plan)
    matches = fees.selection_check(result, baseline)
    result['avgo_dated_legal_trace'] = fees.holding.avgo_legal_trace(result)
    complete = (result['completed_common_months'] == plan['completed_intervals']
                and result['common_marks'] == plan['common_closes']
                and result['last_common_mark'] == plan['last_execution']
                and all(report['stop'] is None for report in result['methods'].values()))
    comparison = fees.full_comparison(result, baseline, plan, inference) if complete else None
    if comparison:
        comparison['rerun'] = comparison.pop('rerun_10bps')
    print(f'{rate} bps: {result["last_common_mark"]}, {result["completed_common_months"]} periods, complete={complete}',
          flush=True)
    return {
        'optimizer_fee_bps_per_side': rate, 'execution_fee_bps_per_side': rate,
        'holding_overlay_evidence_matches_3bps': True, 'matching_selection_draw_receipts': matches,
        'complete_common_window': complete, 'comparison': comparison, 'rerun': result,
    }


def run(workers):
    plan = load_json(PROTOCOL)
    assert plan['id'] == 'M03-M07-development-s01-fee-grid-r1'
    assert tuple(plan['fee_grid_bps_per_side']) == RATES and plan['reference_bps_per_side'] == 3
    assert (plan['control'], plan['comparison']) == fees.ARMS
    for entry in plan['inputs']:
        source = (ROOT / entry['path']).resolve()
        assert source.is_relative_to(ROOT) and file_info(source) == entry
    with ProcessPoolExecutor(max_workers=workers) as pool:
        runs = dict(zip(map(str, RATES), pool.map(run_rate, RATES), strict=True))
    return {
        'id': plan['id'], 'study_classification': plan['study_classification'],
        'reserved_outcomes_read': False, 'candidate_selected': False, 'runs': runs,
        'protocol': file_info(PROTOCOL), 'code': file_info(Path(__file__)),
    }


def compact(result):
    records = {}
    for rate, case in result['runs'].items():
        replay = case['rerun']
        comparison = case['comparison']
        if comparison:
            comparison = {**comparison, 'rerun': {
                key: value for key, value in comparison['rerun'].items()
                if key != 'complete_post_execution_periods'
            }}
            comparison.pop('reference_3bps')
        records[rate] = {
            **case, 'comparison': comparison, 'rerun': {
                'completed_common_months': replay['completed_common_months'],
                'first_common_mark': replay['first_common_mark'],
                'last_common_mark': replay['last_common_mark'],
                'common_marks': replay['common_marks'],
                'stops': {arm: data['stop'] for arm, data in replay['methods'].items()},
            }
        }
    return {**result, 'runs': records}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--workers', type=int, choices=(1, 2, 3), default=2)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run(args.workers)
    archive, summary = OUT / 'result.json.gz', OUT / 'summary.json'
    payload = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    if args.check:
        assert gzip.decompress(archive.read_bytes()) == payload and load_json(summary) == compact(result)
    else:
        archive.write_bytes(gzip.compress(payload, mtime=0))
        save_json(summary, compact(result))


if __name__ == '__main__':
    main()
