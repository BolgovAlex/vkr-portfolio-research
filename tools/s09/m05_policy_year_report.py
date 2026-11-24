"""Package and verify receipts for the completed annual M03 policy pilot."""

import argparse
from decimal import Decimal
from gzip import GzipFile, decompress
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

from tools.s09 import m05_joint_tape
from tools.s09 import m05_policy_year as annual
from tools.stage_close.s03 import ROOT, file_info, load_json


ARCHIVE = annual.OUT / 'result.json.gz'
SUMMARY = annual.OUT / 'summary.json'


def encode_archive(raw):
    stream = BytesIO()
    with GzipFile(fileobj=stream, mode='wb', mtime=0) as archive:
        archive.write(raw)
    return stream.getvalue()


def report(raw):
    result = json.loads(raw)
    source = m05_joint_tape.load()
    evidence = json.loads(m05_joint_tape.OUT.read_text())
    assert json.loads(json.dumps(m05_joint_tape.report(source))) == evidence
    assert list(source.names) == result['security_ids'] and source.origin.isoformat() == result['origin']
    protocol = load_json(annual.PROTOCOL)
    settings, _, _, _ = annual.execution_settings(protocol)
    published = load_json(annual.gate.replay.PROTOCOL)
    extra = [
        m05_joint_tape.OUT, annual.gate.PROTOCOL, annual.gate.replay.PROTOCOL,
        *(ROOT / published[key] for key in ('s04_protocol', 's06_protocol', 'path_protocol')),
        ROOT / 'research/completion/m03_long_common/protocol.json',
        Path(annual.gate.replay.__file__), Path(annual.gate.replay.ENGINE.__file__),
        Path(annual.gate.replay.VERIFIER.__file__), Path(annual.gate.replay.s06_scenarios.__file__),
        Path(annual.gate.replay.s06_paths.__file__), Path(annual.gate.replay.allocation.__file__),
        Path(annual.gate.replay.path_allocation.__file__), Path(__file__),
    ]
    receipts = {}
    for receipt in [*source.receipts, *result['inputs'], *result['code'], *map(file_info, extra)]:
        path = ROOT / receipt['path']
        assert file_info(path) == receipt, path
        receipts[receipt['path']] = receipt

    samples = [{key: value for key, value in sample.items() if key != 'paths'} for sample in result['samples']]
    initial = float(settings['initial_capital_usd'])
    summaries = {
        name: {
            method: {
                'completed': outcome['completed'],
                'loss_usd': initial - outcome['nav_usd'][-1] if outcome['completed'] else None,
                'refusals': outcome['refusals'], 'fills': outcome['fills'],
                'gate_outcomes': outcome['gate_outcomes'],
            } for method, outcome in group.items()
        } for name, group in result['designed_stress']['profiles'].items()
    }
    annual_runs = [
        outcome for sample in result['samples'] for path in sample.get('paths', [])
        for group in path['profiles'].values() for outcome in group.values()
    ]
    mark_count = protocol['horizon'] + 1
    assert all(len(row['nav_usd']) == mark_count for row in annual_runs if row['completed'])
    return {
        'scope': result['scope'], 'origin': result['origin'], 'end': result['end'],
        'source_compatible_issue_count': len(source.names), 'distinct_source_cash_events': len(source.events),
        'outer_annual_paths': sum(len(row.get('paths', [])) for row in result['samples']),
        'complete_policy_years': sum(row['completed'] for row in annual_runs),
        'incomplete_policy_years': sum(not row['completed'] for row in annual_runs),
        'maximum_independent_nav_error_usd': str(max(Decimal(row['max_independent_nav_error_usd']) for row in annual_runs)),
        'source_overlapping_blocks': evidence['overlapping_blocks'],
        'source_nonoverlapping_examples': evidence['nonoverlapping_examples'],
        'samples': samples, 'future_execution_perturbation': result['future_execution_perturbation'],
        'deterministic_stress': {'dates': result['designed_stress']['dates'], 'risk': summaries},
        'uncompressed_result_sha256': sha256(raw).hexdigest(),
        'compressed_result_sha256': sha256(encode_archive(raw)).hexdigest(),
        'receipts': list(receipts.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from-json', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.check == (args.from_json is not None):
        parser.error('choose exactly one of --check or --from-json')
    raw = args.from_json.read_bytes() if args.from_json else decompress(ARCHIVE.read_bytes())
    summary = json.dumps(report(raw), indent=2, allow_nan=False) + '\n'
    archive = encode_archive(raw)
    if args.check:
        assert ARCHIVE.read_bytes() == archive and SUMMARY.read_text() == summary
        print('PASS: M05 archive and transitive source receipts reproduce')
    else:
        ARCHIVE.write_bytes(archive)
        SUMMARY.write_text(summary)


if __name__ == '__main__':
    main()
