"""Verify the saved first studies without fitting models or accessing the network."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha256(path: Path) -> str:
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--raw', action='store_true', help='Also require and hash the optional large raw source snapshots')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    manifest = json.loads((ROOT / 'research/first_research/delivery_manifest.json').read_text(encoding='utf8'))
    entries = list(manifest['files'])
    if args.raw:
        sources = json.loads((ROOT / 'research/first_research/input_sources.json').read_text(encoding='utf8'))
        entries.extend(sources['private_release_assets'])
        entries.extend(sources['public_pinned_raw_sources'])
    errors = []
    checked = []
    for entry in entries:
        relative = entry.get('path', entry.get('local_path'))
        path = (ROOT / relative).resolve()
        if not path.is_relative_to(ROOT.resolve()):
            errors.append({'path': relative, 'reason': 'Path outside repository'})
        elif not path.is_file():
            errors.append({'path': relative, 'reason': 'Missing'})
        elif path.stat().st_size != entry['bytes'] or sha256(path) != entry['sha256']:
            errors.append({'path': relative, 'reason': 'Size or SHA-256 mismatch'})
        else:
            checked.append(relative)
    result = {'status': 'passed' if not errors else 'failed', 'checked_files': len(checked),
              'raw_required': args.raw, 'errors': errors,
              'scope': 'Integrity of saved code, configuration, inputs and results. No research model fits or independent truth claim.'}
    if args.output:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(json.dumps(result, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
