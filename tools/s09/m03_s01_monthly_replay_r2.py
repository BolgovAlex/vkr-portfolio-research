"""Repeat the frozen live-state S01 development grid with recovered held ISRG marks."""

from argparse import ArgumentParser
from hashlib import sha256
import gzip
import json
from pathlib import Path
from unittest.mock import patch

from tools.s09 import m03_retained_isrg as retained
from tools.s09 import m03_s01_monthly_replay as initial
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m03_s01_monthly_replay_r2'
PROTOCOL = OUT / 'protocol.json'
EVIDENCE = OUT / 'isrg_basis.json'


def verify_prefix(before, after):
    checks = {}
    for name, old in before['methods'].items():
        final = after['methods'][name]
        last = before['last_common_mark']
        assert [row for row in final['daily_common'] if row['date'] <= last] == old['daily_common']
        for key in ('orders_common', 'fills_common'):
            assert [row for row in final[key] if row[0] <= last] == old[key]
        entire_initial_decisions = all(final['decisions'].get(day) == state
                                       for day, state in old['decisions'].items())
        assert entire_initial_decisions
        checks[name] = {'last_verified_common_close': last, 'daily_marks_verified': len(old['daily_common']),
                        'orders_fills_unchanged': True, 'entire_initial_decisions_unchanged': True}
    return checks


def run(gamma):
    edition = load_json(PROTOCOL)
    original_path = initial.OUT / f'gamma_{gamma}.json.gz'
    original = json.loads(gzip.decompress(original_path.read_bytes()))
    stable_avgo = initial.fee_case.holding.stable_avgo
    cache = {}

    def overlay(tape):
        processed, alias = stable_avgo(tape)
        updated, evidence = retained.apply(processed)
        cache['retained_isrg'] = evidence
        assert updated[2] is processed[2] and updated[3] is processed[3]
        assert updated[7] <= processed[7]
        return updated, alias

    with patch.object(initial.fee_case.holding, 'stable_avgo', overlay):
        changed = initial.run(gamma)
    prefix = verify_prefix(original['rerun'], changed['rerun'])
    return {**changed, 'id': edition['id'], 'previous_archive': file_info(original_path),
            'revision_protocol': file_info(PROTOCOL), 'retained_isrg_evidence': cache['retained_isrg'],
            'retained_isrg_fixture': file_info(EVIDENCE),
            'original_prefix_verified': prefix,
            'revision_code': list(map(file_info, (Path(__file__), Path(retained.__file__))))}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--gamma', type=int, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run(args.gamma)
    payload = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    summary = {key: value for key, value in result.items() if key != 'rerun'}
    summary['archive_sha256_uncompressed'] = sha256(payload).hexdigest()
    output = OUT / f'gamma_{args.gamma}.json.gz'
    metadata = OUT / f'gamma_{args.gamma}_summary.json'
    if args.check:
        assert gzip.decompress(output.read_bytes()) == payload
        assert load_json(metadata) == summary
    else:
        output.write_bytes(gzip.compress(payload, mtime=0))
        save_json(metadata, summary)
    print(args.gamma, result['last_common_mark'], result['completed_common_months'])


if __name__ == '__main__':
    main()
