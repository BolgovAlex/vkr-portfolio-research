#!/usr/bin/env python3
"""Independently recalculate 2020 statistics from the retained per-Q table."""
from collections import Counter
import csv
from fractions import Fraction
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
BASE = HERE.parent/'auction_itch_cutoff_coverage'
sys.path.insert(0, str(BASE))
from verify_table import CUTS, check_distribution, check_ratio  # noqa: E402


def main():
    result = json.loads((HERE/'result.json').read_text())
    raw = (HERE/'selected.csv.gz').read_bytes()
    if hashlib.sha256(raw).hexdigest() != result['table']['sha256_compressed']:
        raise ValueError('compressed table hash mismatch')
    plain = gzip.decompress(raw)
    if hashlib.sha256(plain).hexdigest() != result['table']['sha256_uncompressed']:
        raise ValueError('plain table hash mismatch')
    rows = list(csv.DictReader(io.StringIO(plain.decode('ascii'))))
    if len(rows) != result['table']['rows'] or len(rows) != result['cohort']['listed_production_unbroken_q']:
        raise ValueError('Q row count mismatch')
    classes = Counter()
    for row in rows:
        price, shares = int(row['q_price_raw_1e4']), int(row['q_shares'])
        status = 'positive' if price > 0 and shares > 0 else 'zero_price_or_volume'
        if row['q_status'] != status or row['q_broken'] != '0' or row['market_category'] not in ('Q','G','S') or row['authenticity'] != 'P':
            raise ValueError('invalid Q cohort row')
        classes[status] += 1
    if classes['positive'] != result['cohort']['positive_q'] or classes['zero_price_or_volume'] != result['cohort']['zero_price_or_volume_q']:
        raise ValueError('cohort split mismatch')
    positive = [row for row in rows if row['q_status'] == 'positive']
    for key, cut, strict in CUTS:
        have = []; prices = []; volumes = []; p_equal = v_equal = both = zero_v = 0
        for row in positive:
            value = row[key+'_time_ns']
            if not value:
                continue
            t, qtime = int(value), int(row['q_time_ns'])
            ref, qprice = int(row[key+'_reference_price_raw_1e4']), int(row['q_price_raw_1e4'])
            paired, qshares = int(row[key+'_paired_shares']), int(row['q_shares'])
            if t >= qtime or (cut is not None and (t >= cut*10**9 if strict else t > cut*10**9)):
                raise ValueError('snapshot cutoff mismatch')
            if (int(row[key+'_ns_before_q']), int(row[key+'_reference_minus_q_price_raw_1e4']), int(row[key+'_paired_minus_q_shares'])) != (qtime-t, ref-qprice, paired-qshares):
                raise ValueError('snapshot delta mismatch')
            have.append(row); zero_v += paired == 0; v_equal += paired == qshares
            volumes.append(Fraction(abs(paired-qshares), qshares))
            if ref > 0:
                p_equal += ref == qprice; both += ref == qprice and paired == qshares
                prices.append(Fraction(abs(ref-qprice)*10000, qprice))
        m = result['snapshot_metrics_positive_q'][key]
        check_ratio(m['available_i'], len(have), len(positive))
        check_ratio(m['reference_price_match'], p_equal, len(prices))
        check_ratio(m['paired_volume_match'], v_equal, len(volumes))
        check_ratio(m['both_match'], both, len(prices))
        check_distribution(m['absolute_price_error_bps'], prices)
        check_distribution(m['absolute_volume_relative_error'], volumes)
        check_ratio(m['absolute_price_error_gt_5bps'], sum(p>5 for p in prices), len(prices))
        check_ratio(m['absolute_volume_error_gt_10pct'], sum(v>Fraction(1,10) for v in volumes), len(volumes))
        if m['zero_reference_not_price_pair'] != len(have)-len(prices) or m['zero_paired_observed'] != zero_v:
            raise ValueError('zero input count mismatch')
    m = result['snapshot_metrics_positive_q']['before_155800']
    a = result['protocol_checks_before_155800']['joint_match_less_than_half']
    b = result['protocol_checks_before_155800']['price_error_gt_5bps_more_than_half']
    for output, metric, less in ((a, m['both_match'], True), (b, m['absolute_price_error_gt_5bps'], False)):
        n, d = metric['count'], metric['denominator']
        met = (2*n < d if less else 2*n > d) if d else None
        if output != {'count': n, 'denominator': d, 'met': met}:
            raise ValueError('predefined criterion mismatch')
    print('OK: {} Q rows, seven snapshots, both protocol checks'.format(len(rows)))


if __name__ == '__main__':
    main()
