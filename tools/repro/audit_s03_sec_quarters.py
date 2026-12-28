import argparse
import calendar
import csv
import hashlib
import io
import json
import math
import zipfile
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import pandas as pd

REPO_HASHES = {
    'data/long_history/fundamentals/companyfacts_cfo_versions.parquet': '8e1be64c6842b4243c97617fd0e4f269c78b6d8872fa81aa201593582e6c946e',
    'research/stages/s03/bridge/provenance_development.parquet': '2b85cd6ad3537e5ef91da0c38ef5f26976d18c20c54c4a2d99218d267562c0d9',
}
ZIP_HASHES = {
    '2017q3': '5aa58d799c4fb3f5f98974eb713696d1aebe747a01a794e7ac58517631b5735d',
    '2020q2': 'bd796ea10c88e21205da013f9c3f6a20b2b14d3de94f0075e9f529e0ef9a3543',
    '2021q4': '30d21449c0488e71dfb88ba8f85644a0e72194864e95111b3c1c120b3514c594',
}
QUARTERS = [
    ('2017q3', '2017-07-01', '2017-09-30'),
    ('2020q2', '2020-04-01', '2020-06-30'),
    ('2021q4', '2021-10-01', '2021-12-31'),
]
CFO_TAG = 'NetCashProvidedByUsedInOperatingActivities'
ASSETS_TAG = 'Assets'


def sha(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as file:
        for block in iter(lambda: file.read(1048576), b''):
            digest.update(block)
    return digest.hexdigest()


def overlap(first, second):
    return first == second or first in second.parents or second in first.parents


def verify_inputs(repo, zip_dir):
    for relative, required_sha in REPO_HASHES.items():
        actual = sha(repo / relative)
        if actual != required_sha:
            raise RuntimeError(
                f'SHA mismatch for repository input {relative}: expected {required_sha}, got {actual}'
            )
    for quarter, required_sha in ZIP_HASHES.items():
        actual = sha(zip_dir / (quarter + '.zip'))
        if actual != required_sha:
            raise RuntimeError(
                f'SHA mismatch for {quarter}.zip: expected {required_sha}, got {actual}'
            )


def read_sec_data(zip_path, accessions):
    with zipfile.ZipFile(zip_path) as archive:
        with archive.open('sub.txt') as file:
            submissions = {
                row['adsh']: row
                for row in csv.DictReader(io.TextIOWrapper(file, encoding='utf-8'), delimiter='\t')
                if row['adsh'] in accessions
            }
        tag_definitions = []
        with archive.open('tag.txt') as file:
            for tag in csv.DictReader(io.TextIOWrapper(file, encoding='utf-8'), delimiter='\t'):
                if tag['tag'] in (ASSETS_TAG, CFO_TAG) and tag['version'].startswith('us-gaap/'):
                    tag_definitions.append({key: tag.get(key) for key in ['tag', 'version', 'doc']})
        facts = defaultdict(list)
        with archive.open('num.txt') as file:
            for fact in csv.DictReader(io.TextIOWrapper(file, encoding='utf-8'), delimiter='\t'):
                if (
                    fact['adsh'] in accessions
                    and fact['tag'] in (ASSETS_TAG, CFO_TAG)
                    and fact['version'].startswith('us-gaap/')
                ):
                    facts[(fact['adsh'], fact['tag'], fact['ddate'])].append(fact)
    return submissions, tag_definitions, facts


def compare_raw(result, row, repo, hash_cache, raw_cache):
    path = (repo / row['source_path']).resolve()
    if not path.is_relative_to(repo):
        raise ValueError(f'source_path resolves outside repo: {row["source_path"]}')
    key = str(path)
    if key not in hash_cache:
        hash_cache[key] = sha(path) if path.is_file() else None
    if hash_cache[key] is None:
        result['raw_sha_status'] = 'missing'
        result['raw_cfo_status'] = 'source_missing'
        result['raw_assets_status'] = 'source_missing'
        return
    result['raw_sha_status'] = 'match' if hash_cache[key] == row['source_sha256'] else 'mismatch'
    if key not in raw_cache:
        with open(path) as file:
            raw_cache[key] = json.load(file)
    concepts = raw_cache[key].get('facts', {}).get('us-gaap', {})
    for kind, tag in [('cfo', CFO_TAG), ('assets', ASSETS_TAG)]:
        data = concepts.get(tag, {}).get('units', {}).get('USD', [])
        values = {
            Decimal(str(fact['val'])) for fact in data
            if fact.get('accn') == row['accession']
            and fact.get('end') == row['period_end']
            and fact.get('filed') == row['filed']
            and (kind == 'assets' or fact.get('start') == row['period_start'])
        }
        if not values:
            status = 'missing'
        elif len(values) == 1 and Decimal(str(row[kind + '_usd'])) in values:
            status = 'match'
        else:
            status = 'mismatch_or_ambiguous'
        result['raw_' + kind + '_status'] = status


def compare_sec(result, row, facts):
    end_date = pd.Timestamp(row['period_end'])
    previous_end = end_date.replace(day=1) - pd.Timedelta(days=1)
    current_end = end_date.replace(day=calendar.monthrange(end_date.year, end_date.month)[1])
    rounded = min((previous_end, current_end), key=lambda date: abs((end_date - date).days))
    rounded_date = rounded.strftime('%Y%m%d')
    result['date_is_rounded'] = end_date.strftime('%Y%m%d') != rounded_date
    for kind, tag, qtrs in [('cfo', CFO_TAG, '4'), ('assets', ASSETS_TAG, '0')]:
        candidates = facts.get((row['accession'], tag, rounded_date), [])
        eligible = [
            fact for fact in candidates
            if fact['uom'] == 'USD' and not fact['segments']
            and not fact['coreg'] and fact['qtrs'] == qtrs
        ]
        values = {Decimal(fact['value']) for fact in eligible if fact['value']}
        expected = Decimal(str(row[kind + '_usd']))
        result['sec_' + kind + '_candidates'] = len(eligible)
        result['sec_' + kind + '_distinct_values'] = len(values)
        result['sec_' + kind + '_values'] = '|'.join(map(str, sorted(values)))
        if not values:
            status = 'tag_or_context_absent'
        elif len(values) == 1 and expected in values:
            status = 'match'
        elif len(values) > 1:
            status = 'ambiguous'
        else:
            status = 'mismatch'
        result['sec_' + kind + '_status'] = status
        result['sec_' + kind + '_other_contexts'] = len(candidates) - len(eligible)
    result['sec_pair_status'] = (
        'match' if result['sub_status'] == 'match'
        and result['sec_cfo_status'] == 'match' and result['sec_assets_status'] == 'match'
        else 'not_matched'
    )
    ratio = float(Decimal(str(row['cfo_usd'])) / Decimal(str(row['assets_usd'])))
    result['ratio_status'] = (
        'match' if math.isclose(ratio, row['cfo_to_assets'], rel_tol=1e-12, abs_tol=1e-12)
        else 'mismatch'
    )


def make_receipt():
    return {
        'required_inputs': {
            'repo_sha256': REPO_HASHES,
            'zip_sha256': ZIP_HASHES,
            'all_sha256_verified': True,
        },
        'optional_raw_companyfacts': {
            'description': 'Read only when present at saved source_path under repo; SHA and facts reported independently in each comparison, missing files do not block SEC audit',
            'by_quarter': {},
        },
        'spec_url': 'https://www.sec.gov/files/financial-statement-data-sets.pdf',
        'dataset_url': 'https://www.sec.gov/dera/data/financial-statement-data-sets.html',
        'method': {
            'scope': 'File dates in the three fixed quarters, through 2021-12-31; versions at distinct CIK/accession/period_end grain',
            'facts': 'SEC primary statements, exact us-gaap Assets and NetCashProvidedByUsedInOperatingActivities; USD, no segments or coreg; qtrs 0 and 4',
            'period_caveat': 'SEC ddate rounded to nearest month-end and qtrs rounded to nearest quarter; NUM does not establish exact period boundaries',
            'scope_caveat': 'Selected saved versions only; not proof of selection completeness, market backtest or portfolio return',
            'sec_reprocessing': 'SEC reprocessed historical datasets in December 2024; these are not historical 2021 snapshots',
        },
        'quarters': {},
    }


def run(repo, zip_dir, output_dir):
    verify_inputs(repo, zip_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    versions = pd.read_parquet(repo / 'data/long_history/fundamentals/companyfacts_cfo_versions.parquet')
    bridge = pd.read_parquet(repo / 'research/stages/s03/bridge/provenance_development.parquet')
    receipt = make_receipt()
    all_rows = []

    for quarter, start, end in QUARTERS:
        selected = versions[versions.filed.between(start, end)].copy()
        bridge_rows = bridge[bridge.source_filed.between(start, end)].copy()
        keys = ['cik', 'accession', 'period_end']
        if selected.duplicated(keys).any():
            raise RuntimeError(f'duplicate source keys in {quarter}')
        grouped_bridge = (
            bridge_rows.groupby(['issuer_cik', 'accession', 'period_end'], dropna=False)
            .agg(
                provenance_rows=('security_id', 'size'),
                bridge_ratio_count=('reported_operating_cashflow_total_to_assets_end', 'nunique'),
                bridge_ratio=('reported_operating_cashflow_total_to_assets_end', 'first'),
                bridge_sha_count=('source_sha256', 'nunique'),
                bridge_sha=('source_sha256', 'first'),
                bridge_filed_count=('source_filed', 'nunique'),
                bridge_filed=('source_filed', 'first'),
            )
            .reset_index()
            .rename(columns={'issuer_cik': 'cik'})
        )
        accessions = set(selected.accession)
        submissions, tag_definitions, facts = read_sec_data(zip_dir / (quarter + '.zip'), accessions)
        joined = selected.merge(grouped_bridge, on=keys, how='outer', indicator=True, validate='one_to_one')
        hash_cache = {}
        raw_cache = {}

        for row in joined.to_dict('records'):
            result = {'quarter': quarter, **row}
            submission = submissions.get(row['accession'])
            if submission is None:
                result['sub_status'] = 'missing'
            elif (
                str(int(row['cik'])) == str(int(submission['cik']))
                and str(row['filed']).replace('-', '') == submission['filed']
            ):
                result['sub_status'] = 'match'
            else:
                result['sub_status'] = 'cik_or_filed_mismatch'
            result['sub_form'] = submission['form'] if submission else ''
            result['sub_period'] = submission['period'] if submission else ''
            if row['_merge'] not in ('left_only', 'right_only'):
                matches = (
                    row['bridge_ratio_count'] == 1 and row['bridge_sha_count'] == 1
                    and row['bridge_filed_count'] == 1
                    and abs(row['bridge_ratio'] - row['cfo_to_assets']) < 1e-12
                    and row['bridge_sha'] == row['source_sha256']
                    and row['bridge_filed'] == row['filed']
                )
                result['bridge_status'] = 'match' if matches else 'mismatch_or_ambiguous'
            else:
                result['bridge_status'] = row['_merge']
            if row['_merge'] != 'right_only':
                compare_raw(result, row, repo, hash_cache, raw_cache)
                compare_sec(result, row, facts)
            all_rows.append(result)

        quarter_rows = [row for row in all_rows if row['quarter'] == quarter]
        status_columns = [
            '_merge', 'sub_status', 'bridge_status', 'sec_cfo_status', 'sec_assets_status',
            'sec_pair_status', 'ratio_status', 'date_is_rounded',
        ]
        receipt['quarters'][quarter] = {
            'url': 'https://www.sec.gov/files/dera/data/financial-statement-data-sets/' + quarter + '.zip',
            'sha256': ZIP_HASHES[quarter],
            'versions_distinct_cik_accession_period': len(selected),
            'bridge_rows': len(bridge_rows),
            'bridge_distinct_cik_accession_period': len(grouped_bridge),
            'statuses': {
                column: dict(Counter(str(row.get(column, '')) for row in quarter_rows))
                for column in status_columns
            },
        }
        receipt['quarters'][quarter].update({
            'versions_accessions': int(selected.accession.nunique()),
            'versions_ciks': int(selected.cik.nunique()),
            'tag_definitions': tag_definitions,
            'bridge_accessions': int(grouped_bridge.accession.nunique()),
            'bridge_ciks': int(grouped_bridge.cik.nunique()),
            'bridge_sec_pair_status': dict(Counter(
                row.get('sec_pair_status', '') for row in quarter_rows if row['_merge'] == 'both'
            )),
        })
        raw_columns = ['raw_sha_status', 'raw_cfo_status', 'raw_assets_status']
        receipt['optional_raw_companyfacts']['by_quarter'][quarter] = {
            column: dict(Counter(str(row.get(column, '')) for row in quarter_rows))
            for column in raw_columns
        }
        print(quarter, json.dumps(receipt['quarters'][quarter]['statuses']), flush=True)

    pd.DataFrame(all_rows).to_csv(output_dir / 'comparisons.csv', index=False)
    with open(output_dir / 'receipt.json', 'w') as file:
        json.dump(receipt, file, indent=2, ensure_ascii=False)


def main():
    parser = argparse.ArgumentParser(description='SEC quarterly audit of saved S03 CFO / Assets versions')
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--zip-dir', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    repo = args.repo.resolve()
    zip_dir = args.zip_dir.resolve()
    output_dir = args.output_dir.resolve()
    if overlap(output_dir, repo) or overlap(output_dir, zip_dir):
        parser.error('output-dir must be separate from repo and zip-dir, without directory nesting')
    run(repo, zip_dir, output_dir)


if __name__ == '__main__':
    main()
