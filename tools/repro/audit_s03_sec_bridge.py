#!/usr/bin/env python3
"""Audit every published bridge key against SEC quarterly data, without network access."""
import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

from tools.repro import audit_s03_sec_quarters as audit

REPO = Path(__file__).resolve().parents[2]
KEYS = ['cik', 'accession', 'period_end']
CONTROL = ['2017q3', '2020q2', '2021q4']
ALL = [f'{year}q{quarter}' for year in range(2009, 2022) for quarter in range(1, 5)
       if (year, quarter) >= (2009, 4)]
EXPECTED = {'control': (43, 249), 'full': (2587, 27424)}


def quarter_of(date):
    date = pd.Timestamp(date)
    return f'{date.year}q{(date.month - 1) // 3 + 1}'


def next_quarter(q):
    year, quarter = int(q[:4]), int(q[-1])
    return f'{year + 1}q1' if quarter == 4 else f'{year}q{quarter + 1}'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', type=Path, default=REPO)
    parser.add_argument('--zip-dir', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--mode', choices=['control', 'full'], required=True)
    args = parser.parse_args()
    repo, zip_dir, out = args.repo.resolve(), args.zip_dir.resolve(), args.output_dir.resolve()
    existing = Path(audit.__file__).resolve()
    existing_sha = hashlib.sha256(existing.read_bytes()).hexdigest()
    if existing_sha != 'dd425f8bfbc94ed0ed669cbd23a0829e9da300b04f269a950cc56e1f7545ac7b':
        raise RuntimeError(f'existing audit hash differs: {existing_sha}')
    if audit.overlap(out, repo) or audit.overlap(out, zip_dir):
        parser.error('output must be separate from repository and input archives')
    quarters = CONTROL if args.mode == 'control' else ALL
    missing = [q for q in quarters if not (zip_dir / f'{q}.zip').is_file()]
    if missing:
        parser.error('missing required archives: ' + ', '.join(missing))
    hashes = {str(p): audit.sha(repo / p) for p in audit.REPO_HASHES}
    if hashes != audit.REPO_HASHES:
        raise RuntimeError(f'repository input hashes differ: {hashes}')
    zip_hashes = {q: audit.sha(zip_dir / f'{q}.zip') for q in quarters}
    for q, expected_hash in audit.ZIP_HASHES.items():
        if q in zip_hashes and zip_hashes[q] != expected_hash:
            raise RuntimeError(f'archive hash mismatch: {q}')
    bridge = pd.read_parquet(repo / 'research/stages/s03/bridge/provenance_development.parquet')
    versions = pd.read_parquet(repo / 'data/long_history/fundamentals/companyfacts_cfo_versions.parquet')
    bridge = bridge[bridge.accession.notna()].copy().rename(columns={'issuer_cik': 'cik'})
    if bridge[KEYS + ['source_filed']].isna().any().any():
        raise RuntimeError('bridge has missing key or filed date')
    bridge['quarter'] = bridge.source_filed.map(quarter_of)
    bridge = bridge[bridge.quarter.isin(quarters)].copy()
    if versions.duplicated(KEYS).any():
        raise RuntimeError('duplicate keys in versions input')
    grouped = bridge.groupby(KEYS, dropna=False, sort=True).agg(
        provenance_rows=('security_id', 'size'),
        bridge_ratios=('reported_operating_cashflow_total_to_assets_end', lambda x: list(x)),
        bridge_sha=('source_sha256', lambda x: sorted(set(str(y) for y in x))),
        bridge_filed=('source_filed', lambda x: sorted(set(str(y) for y in x))),
        bridge_statuses=('fundamental_status', lambda x: sorted(set(str(y) for y in x))),
        quarter=('quarter', 'first'),
    ).reset_index()
    if (len(grouped), len(bridge)) != EXPECTED[args.mode]:
        raise RuntimeError(f'wrong bridge scope: {len(grouped)} keys, {len(bridge)} rows')
    merged = grouped.merge(versions, on=KEYS, how='left', indicator=True, validate='one_to_one')
    # Read each archive once, including previous-quarter accessions for the boundary fallback
    accessions = defaultdict(set)
    for row in grouped.itertuples(index=False):
        accessions[row.quarter].add(row.accession)
        accessions[next_quarter(row.quarter)].add(row.accession)
    archive_data, errors = {}, {}
    for q in sorted(accessions.keys() & set(quarters)):
        archive = zip_dir / f'{q}.zip'
        try:
            sub, tags, facts = audit.read_sec_data(archive, accessions[q])
            archive_data[q] = (sub, facts)
            print(f'{q}: {len(sub)} submissions, {len(facts)} fact keys', flush=True)
        except Exception as exc:
            errors[q] = f'{type(exc).__name__}: {exc}'
            print(f'{q}: {errors[q]}', flush=True)
    results = []
    for row in merged.to_dict('records'):
        q = row['quarter']
        result = {k: row[k] for k in KEYS + ['quarter', 'provenance_rows']}
        result.update({'filed': row['bridge_filed'][0] if len(row['bridge_filed']) == 1 else '',
                       'fundamental_statuses': '|'.join(row['bridge_statuses']),
                       'version_status': str(row['_merge']), 'sec_location': '',
                       'sub_status': 'missing', 'sub_form': '', 'sub_period': '',
                       'sec_cfo_status': 'unknown', 'sec_assets_status': 'unknown',
                       'sec_pair_status': 'unknown', 'ratio_status': 'unknown', 'bridge_status': 'unknown'})
        if row['_merge'] != 'both':
            results.append(result)
            continue
        ratios = row['bridge_ratios']
        result['bridge_status'] = ('match' if len(row['bridge_sha']) == len(row['bridge_filed']) == 1
            and row['bridge_sha'][0] == row['source_sha256'] and row['bridge_filed'][0] == row['filed']
            and all(pd.notna(x) and abs(x - row['cfo_to_assets']) < 1e-12 for x in ratios)
            else 'mismatch_or_ambiguous')
        result['source_cfo_usd'] = row['cfo_usd']
        result['source_assets_usd'] = row['assets_usd']
        result['source_ratio'] = row['cfo_to_assets']
        result['source_period_start'] = row['period_start']
        found = None
        for location in (q, next_quarter(q)):
            sub, facts = archive_data.get(location, ({}, {}))
            if row['accession'] in sub:
                found = (location, sub[row['accession']], facts)
                break
        if found:
            location, submission, facts = found
            result['sec_location'] = location
            result['sub_form'], result['sub_period'] = submission['form'], submission['period']
            try:
                result['sub_status'] = ('match' if int(row['cik']) == int(submission['cik'])
                    and row['filed'].replace('-', '') == submission['filed'] else 'cik_or_filed_mismatch')
                audit.compare_sec(result, row, facts)
                # Preserve the exact selected candidate taxonomy versions and contexts for review
                for kind, tag in [('cfo', audit.CFO_TAG), ('assets', audit.ASSETS_TAG)]:
                    end = pd.Timestamp(row['period_end'])
                    prev = end.replace(day=1) - pd.Timedelta(days=1)
                    curr = end + pd.offsets.MonthEnd(0)
                    rounded = min((prev, curr), key=lambda x: abs((end - x).days)).strftime('%Y%m%d')
                    candidates = facts.get((row['accession'], tag, rounded), [])
                    result[f'sec_{kind}_versions'] = '|'.join(sorted({x['version'] for x in candidates}))
                    result[f'sec_{kind}_contexts'] = '|'.join(sorted({
                        f"{x['uom']};qtrs={x['qtrs']};segments={x['segments']};coreg={x['coreg']}"
                        for x in candidates}))
            except Exception as exc:
                result['error'] = f'{type(exc).__name__}: {exc}'
                result['sec_pair_status'] = 'unknown_error'
        else:
            locations = [q, next_quarter(q)]
            result['sub_status'] = ('unknown_archive_error' if any(x in errors for x in locations)
                else 'unknown_next_archive_missing' if next_quarter(q) not in archive_data
                else 'missing_in_both_archives')
        results.append(result)
    out.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame(results)
    frame.to_csv(out / 'comparisons.csv', index=False)
    status_cols = ['version_status', 'bridge_status', 'sub_status', 'sec_cfo_status', 'sec_assets_status', 'sec_pair_status', 'ratio_status']
    uncertain = frame[(frame['version_status'] != 'both') | (frame[status_cols[1:]] != 'match').any(axis=1)]
    uncertain.to_csv(out / 'exceptions.csv', index=False)
    counts = {column: dict(Counter(frame[column].fillna('unknown').astype(str))) for column in status_cols}
    weighted = {column: {str(k): int(v) for k, v in frame.groupby(column, dropna=False).provenance_rows.sum().items()} for column in status_cols}
    receipt = {'mode': args.mode, 'repository_inputs_sha256': hashes, 'existing_audit_sha256': existing_sha,
        'audit_sha256': audit.sha(Path(__file__)), 'zip_sha256': zip_hashes, 'required_quarters': quarters,
        'archive_read_errors': errors, 'bridge_rows': len(bridge), 'bridge_keys': len(grouped),
        'bridge_fundamental_statuses': dict(Counter(bridge.fundamental_status.fillna('unknown').astype(str))),
        'by_key': counts, 'by_bridge_row': weighted, 'exception_keys': len(uncertain),
        'limitations': ['SEC data are reprocessed and are not proof of historical point-in-time availability',
            'NUM ddate and qtrs are rounded; they do not establish the exact CFO period start',
            'SUB period is reported as context and can differ from the fact period end',
            'Boundary fallback checks the next archive only within the audit scope and for the same accession',
            'Only the published bridge rows with a non-null accession are covered'],
        'outputs_sha256': {'comparisons.csv': audit.sha(out / 'comparisons.csv'), 'exceptions.csv': audit.sha(out / 'exceptions.csv')}}
    (out / 'receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'keys': len(grouped), 'bridge_rows': len(bridge), 'statuses': counts, 'errors': errors}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
