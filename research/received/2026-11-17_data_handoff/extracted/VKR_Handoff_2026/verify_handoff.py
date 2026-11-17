"""Verify the transferred package without network or optional dependencies."""
from pathlib import Path
import argparse
import hashlib
import json
import sys


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, help='Folder containing the separate DFP and ITR ZIP files')
    parser.add_argument('--require-data', action='store_true', help='Treat absent external data ZIPs as a failure')
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    manifest = json.loads((root / 'FILE_MANIFEST.json').read_text(encoding='utf-8'))
    bad, checked, absent = [], 0, []
    for item in manifest['package_files']:
        relative = Path(item['path'])
        if relative.is_absolute() or '..' in relative.parts:
            bad.append({'path': str(relative), 'reason': 'unsafe manifest path'})
            continue
        path = root / relative
        if not path.is_file():
            bad.append({'path': str(relative), 'reason': 'missing'})
        elif path.stat().st_size != item['bytes'] or digest(path) != item['sha256']:
            bad.append({'path': str(relative), 'reason': 'size or hash mismatch'})
        else:
            checked += 1
    external_checked = 0
    for item in manifest['original_deliverables']:
        if item['included_in_core']:
            continue
        path = (args.data_dir or root.parent) / item['filename']
        if not path.is_file():
            absent.append(item['filename'])
        elif path.stat().st_size != item['bytes'] or digest(path) != item['sha256']:
            bad.append({'path': str(path), 'reason': 'external size or hash mismatch'})
        else:
            external_checked += 1
    ok = not bad and not (args.require_data and absent)
    result = {'status': 'PASS' if ok else 'FAIL', 'core_files_verified': checked,
              'external_archives_verified': external_checked,
              'external_archives_not_present': absent, 'errors': bad,
              'note': 'Integrity only; this does not certify economic correctness or backtest readiness.'}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
