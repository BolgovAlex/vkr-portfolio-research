"""Freeze the saved study delivery; excludes optional raw files and itself."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import subprocess

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'research/first_research/delivery_manifest.json'
PREFIXES = ('.research_work/first_research/', 'data/first_research_us/',
            'research/first_research/', 'research/first_research_results/')
EXTRA = {'requirements-first-research.txt', 'tools/verify_first_research.py',
         '.research_work/sp500_intervals_received.csv'}
EXCLUDE = {'research/first_research/delivery_manifest.json',
           'research/first_research/delivery_integrity_check.json'}


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def main():
    if OUTPUT.exists():
        raise FileExistsError('Preserve the frozen delivery manifest; use a new version for a later delivery')
    names = subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=ROOT).decode('utf8').split('\0')
    selected = sorted({name for name in names if name and name not in EXCLUDE
                       and (name.startswith(PREFIXES) or name in EXTRA)
                       and (ROOT / name).is_file()})
    assert EXTRA.issubset(selected)
    files = [{'path': name, 'bytes': (ROOT / name).stat().st_size, 'sha256': digest(ROOT / name)} for name in selected]
    assert all('/raw_sec/' not in item['path'] and '/cache/' not in item['path'] for item in files)
    data = {'id': 'first-studies-delivery-20261117-01', 'created_at': datetime.now(timezone.utc).isoformat(),
            'scope': 'Saved exploratory studies, code, inputs, protocols, predictions and reviews. Frozen transfer snapshot, not an assertion of source truth.',
            'excluded': 'Optional raw SEC/Yahoo release snapshots and public pinned OpenAP/FNSPID raw files are in input_sources.json. This manifest and its verification output are excluded to avoid circular hashes.',
            'active_forecast_protocol': 'forecast-pilot-20261117-r2',
            'pre_fit_freeze_commit': 'c30322d33ed6749aa69eb1c998b8c399d9229aaa',
            'models_fitted': 35, 'files': files}
    OUTPUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(json.dumps({'files': len(files), 'bytes': sum(item['bytes'] for item in files), 'status': 'delivery_frozen'}))


if __name__ == '__main__':
    main()
