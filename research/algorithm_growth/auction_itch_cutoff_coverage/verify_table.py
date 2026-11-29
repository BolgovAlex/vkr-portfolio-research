#!/usr/bin/env python3
"""Recompute coverage and order statistics from the saved, hashed per-Q table."""
from collections import Counter
import csv
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
import gzip
import hashlib
import io
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CUTS = [('at_1555', 57300, False), ('at_155730', 57450, False), ('at_155755', 57475, False),
        ('at_155759', 57479, False), ('before_155800', 57480, True), ('at_155955', 57595, False),
        ('last_before_q', None, True)]


def number(x):
    return str((Decimal(x.numerator)/Decimal(x.denominator)).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP))


def check_ratio(obj, count, denominator):
    actual = (obj['count'], obj['denominator'], obj['share'])
    expected = (count, denominator, number(Fraction(count, denominator)) if denominator else None)
    if actual != expected:
        raise ValueError('ratio mismatch {} != {}'.format(actual, expected))


def check_distribution(obj, values):
    values.sort()
    n=len(values)
    if n:
        median=values[n//2] if n%2 else (values[n//2-1]+values[n//2])/2
        p95=values[(95*n+99)//100-1]
        expected=(n,number(median),number(p95))
    else:
        expected=(0,None,None)
    actual=(obj['n'],obj['median'],obj['p95_nearest_rank'])
    if actual!=expected:
        raise ValueError('distribution mismatch')


def main():
    result=json.loads((HERE/'result.json').read_text())
    compressed=(HERE/'selected.csv.gz').read_bytes()
    if hashlib.sha256(compressed).hexdigest()!=result['table']['sha256_compressed']:
        raise ValueError('compressed hash mismatch')
    plain=gzip.decompress(compressed)
    if hashlib.sha256(plain).hexdigest()!=result['table']['sha256_uncompressed']:
        raise ValueError('table hash mismatch')
    rows=list(csv.DictReader(io.StringIO(plain.decode('ascii'))))
    if len(rows)!=result['table']['rows']:
        raise ValueError('row count mismatch')
    cohorts=Counter()
    for r in rows:
        price,shares=int(r['q_price_raw_1e4']),int(r['q_shares'])
        status='positive' if price>0 and shares>0 else 'zero_price_or_volume'
        if r['q_status']!=status or r['q_broken']!='0':
            raise ValueError('Q status mismatch')
        cohorts[status]+=1
    if cohorts['positive']!=result['cohort']['positive_q'] or cohorts['zero_price_or_volume']!=result['cohort']['zero_price_or_volume_q']:
        raise ValueError('cohort count mismatch')
    pos=[r for r in rows if r['q_status']=='positive']
    for key,cut,strict in CUTS:
        have=[]; price=[]; volume=[]; price_exact=0; volume_exact=0; both=0; zero_paired=0
        for r in pos:
            t=r[key+'_time_ns']
            if not t:
                continue
            t=int(t); qtime=int(r['q_time_ns']); qprice=int(r['q_price_raw_1e4']); qshares=int(r['q_shares'])
            ref=int(r[key+'_reference_price_raw_1e4']); paired=int(r[key+'_paired_shares'])
            if t>=qtime or (cut is not None and (t>=cut*10**9 if strict else t>cut*10**9)):
                raise ValueError('cutoff mismatch')
            if int(r[key+'_ns_before_q'])!=qtime-t or int(r[key+'_reference_minus_q_price_raw_1e4'])!=ref-qprice or int(r[key+'_paired_minus_q_shares'])!=paired-qshares:
                raise ValueError('derived field mismatch')
            have.append(r); zero_paired+=paired==0; volume_exact+=paired==qshares
            volume.append(Fraction(abs(paired-qshares),qshares))
            if ref>0:
                price_exact+=ref==qprice; both+=(ref==qprice and paired==qshares)
                price.append(Fraction(abs(ref-qprice)*10000,qprice))
        m=result['snapshot_metrics_positive_q'][key]
        check_ratio(m['available_i'],len(have),len(pos))
        check_ratio(m['reference_price_match'],price_exact,len(price))
        check_ratio(m['paired_volume_match'],volume_exact,len(volume))
        check_ratio(m['both_match'],both,len(price))
        check_distribution(m['absolute_price_error_bps'],price)
        check_distribution(m['absolute_volume_relative_error'],volume)
        check_ratio(m['absolute_price_error_gt_5bps'],sum(p>5 for p in price),len(price))
        check_ratio(m['absolute_volume_error_gt_10pct'],sum(v>Fraction(1,10) for v in volume),len(volume))
        if m['zero_reference_not_price_pair']!=len(have)-len(price) or m['zero_paired_observed']!=zero_paired:
            raise ValueError('zero input count mismatch')
    print('OK: {} Q rows, seven snapshots and summary metrics'.format(len(rows)))


if __name__=='__main__':
    main()
