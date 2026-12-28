"""Bundle the collected public SEC snapshot without adding it to Git.

Archive names are relative to fundamental_inputs. All files under raw_sec are
included except the _bundle directory. Source bodies are checked against the
download manifest before packaging; the archive is integrity-tested afterward.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import shutil
import zipfile

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'data/first_research_us/fundamental_inputs'
RAW = OUT / 'raw_sec'
BUNDLE = RAW / '_bundle'


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def main():
    BUNDLE.mkdir(exist_ok=True)
    target = BUNDLE / 'sec_raw_20261117.zip'
    temporary = BUNDLE / 'sec_raw_20261117.zip.partial'
    source_manifest = OUT / 'sec_download_manifest.json'
    download = json.loads(source_manifest.read_text(encoding='utf-8-sig'))
    expected = {entry['path']: entry for entry in download['files']}
    paths = sorted(
        path for path in RAW.rglob('*')
        if path.is_file() and '_bundle' not in path.relative_to(RAW).parts
    )
    inventory = []
    body_matches = 0
    for path in paths:
        repo_path = path.relative_to(ROOT).as_posix()
        digest = sha256(path)
        size = path.stat().st_size
        if repo_path in expected:
            item = expected[repo_path]
            if digest != item['sha256'] or size != item['bytes']:
                raise ValueError('Downloaded body differs from manifest: ' + repo_path)
            body_matches += 1
        inventory.append({
            'archive_path': path.relative_to(OUT).as_posix(),
            'source_path': repo_path,
            'bytes': size,
            'sha256': digest,
        })
    if body_matches != len(expected):
        raise ValueError('Not all downloaded bodies were found')
    print(json.dumps({'stage': 'source_hashes_verified', 'files': len(paths), 'bodies': body_matches}), flush=True)
    with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=3, allowZip64=True) as archive:
        for path in paths:
            info = zipfile.ZipInfo(path.relative_to(OUT).as_posix(), date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info._compresslevel = 3
            info.external_attr = 0o644 << 16
            with path.open('rb') as source, archive.open(info, 'w', force_zip64=True) as dest:
                shutil.copyfileobj(source, dest, length=1024 * 1024)
    with zipfile.ZipFile(temporary, 'r') as archive:
        failure = archive.testzip()
        if failure is not None:
            raise ValueError('ZIP integrity error: ' + failure)
        if archive.namelist() != [item['archive_path'] for item in inventory]:
            raise ValueError('ZIP inventory mismatch')
    temporary.replace(target)
    result = {
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'status': 'prepared_locally_not_uploaded',
        'scope': 'Public SEC CompanyFacts/Submissions downloaded snapshot; not a historical point-in-time security master.',
        'archive_file': target.relative_to(ROOT).as_posix(),
        'archive_bytes': target.stat().st_size,
        'archive_sha256': sha256(target),
        'file_count': len(inventory),
        'source_total_bytes': sum(item['bytes'] for item in inventory),
        'downloaded_body_count': body_matches,
        'downloaded_body_bytes': download['raw_bytes'],
        'source_download_manifest': source_manifest.relative_to(ROOT).as_posix(),
        'source_download_manifest_sha256': sha256(source_manifest),
        'code_file': Path(__file__).relative_to(ROOT).as_posix(),
        'code_sha256': sha256(Path(__file__)),
        'python_version': platform.python_version(),
        'compression': 'ZIP_DEFLATED level 3; fixed 1980 timestamps and sorted relative paths; ZIP64 allowed.',
        'excluded': ['raw_sec/_bundle and all descendants'],
        'extraction_directory': 'data/first_research_us/fundamental_inputs',
        'checks': {
            'all_900_downloaded_bodies_match_manifest': body_matches == 900,
            'all_archive_entries_match_inventory': True,
            'zip_crc_integrity': True,
            'no_bundle_self_inclusion': all('/_bundle/' not in item['archive_path'] for item in inventory),
        },
        'files': inventory,
    }
    (OUT / 'sec_raw_bundle_manifest.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(json.dumps({key: result[key] for key in ('status', 'archive_file', 'archive_bytes', 'archive_sha256', 'file_count', 'checks')}), flush=True)


if __name__ == '__main__':
    main()
