#!/usr/bin/env python3
"""Collect every fixed metric for the two specified dates without reselection."""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent/'auction_itch_cutoff_coverage'/'result.json'
EXPECTED = '473d2575fbb79793ef3b28900c50aa60b2259ccd6659702caff266466b1644af'


def describe(result):
    metrics = result['snapshot_metrics_positive_q']
    selected = metrics['before_155800']
    def check(metric, less):
        n, d = metric['count'], metric['denominator']
        return {'count': n, 'denominator': d, 'met': (2*n < d if less else 2*n > d) if d else None}
    return {'source': result['source'], 'cohort': result['cohort'], 'all_seven_snapshots': metrics,
            'protocol_checks_before_155800': {
                'joint_match_less_than_half': check(selected['both_match'], True),
                'price_error_gt_5bps_more_than_half': check(selected['absolute_price_error_gt_5bps'], False)}}


def main():
    raw = OLD.read_bytes()
    if hashlib.sha256(raw).hexdigest() != EXPECTED:
        raise ValueError('2019 receipt changed')
    a = json.loads(raw)
    b = json.loads((HERE/'result.json').read_text())
    if a['source']['date'] != '2019-12-30' or b['source']['date'] != '2020-01-30':
        raise ValueError('dates mismatch')
    if describe(b)['protocol_checks_before_155800'] != b['protocol_checks_before_155800']:
        raise ValueError('2020 criteria mismatch')
    print(json.dumps({'2019-12-30': describe(a), '2020-01-30': describe(b)}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
