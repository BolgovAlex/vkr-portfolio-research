"""Compare reference and cached projections on two full paired annual ledgers."""

import argparse
import json
import platform
import resource
from time import perf_counter

from tools.s09 import m05_policy_year_scale as scale


def compare(reference, candidate):
    for profile in reference:
        for method in scale.annual.METHODS:
            old_trace, old_audit, old_daily, old_decisions = reference[profile][method]
            new_trace, new_audit, new_daily, new_decisions = candidate[profile][method]
            assert (old_trace, old_audit, old_daily) == (new_trace, new_audit, new_daily)
            assert old_decisions.keys() == new_decisions.keys()
            for day, (weights, decision) in old_decisions.items():
                changed_weights, changed_decision = new_decisions[day]
                assert weights == changed_weights
                for field in ('status', 'submitted_fraction', 'after_trade'):
                    assert decision[field] == changed_decision[field]


def run(widths):
    plan, source, args = scale.context()
    profiles = args[1]['profiles']
    results = []
    for width in widths:
        task = scale.commitments(plan, source, args[1], width)[0]
        scenario = scale.annual.draw_scenario(source, task['starts'], width, args[0])
        started = perf_counter()
        reference = scale.annual.play_path(source, scenario, *args, traces=True)
        reference_seconds = perf_counter() - started
        started = perf_counter()
        candidate = scale.cached_play_path(source, scenario, *args, traces=True)
        candidate_seconds = perf_counter() - started
        compare(reference, candidate)
        results.append({
            'width': width, 'starts': task['starts'], 'reference_seconds': reference_seconds,
            'cached_seconds': candidate_seconds,
            'peak_resident_memory_native': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            'path_profile_policy_pairs': len(profiles) * len(scale.annual.METHODS),
            'exact_trace_match': True, 'nav_rows_per_trace': args[1]['horizon'] + 1,
        })
    return {'platform': platform.system(), 'machine': platform.machine(), 'results': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--width', type=int, action='append', choices=[21, 63])
    args = parser.parse_args()
    print(json.dumps(run(args.width or [21, 63]), indent=2))


if __name__ == '__main__':
    main()
