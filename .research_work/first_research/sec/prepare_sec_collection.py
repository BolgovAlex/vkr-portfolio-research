"""Prepare a bounded, provisional SEC issuer collection. No model fitting."""
from pathlib import Path
from datetime import datetime, timezone
import csv
import json
import hashlib
import shutil

ROOT = Path(__file__).resolve().parents[3]
WORK = Path(__file__).resolve().parent
OUT = ROOT / 'data/first_research_us/fundamental_inputs'
RAW = OUT / 'raw_sec'


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf8')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    universe_path = ROOT / 'data/first_research_us/price_inputs/universe_20211231.csv'
    metadata_path = ROOT / '.research_work/community_data_audit/hf_defeatbeta_tickers.json'
    universe = list(csv.DictReader(universe_path.open(encoding='utf-8-sig', newline='')))
    metadata = json.loads(metadata_path.read_text(encoding='utf-8-sig'))
    by_ticker = {x['ticker']: x for x in metadata.values()}
    mapped, issuer_tickers = [], {}
    for row in universe:
        symbol = row['ticker']
        key = symbol if symbol in by_ticker else symbol.replace('.', '-')
        candidate = by_ticker.get(key)
        cik = int(candidate.get('cik_str') or 0) if candidate else 0
        if symbol == 'FB':
            candidate, cik = None, 0
        record = {
            'ticker': symbol,
            'lookup_ticker': key if candidate else '',
            'cik': f'{cik:010d}' if cik else '',
            'issuer_title_from_current_metadata': candidate.get('title', '') if candidate else '',
            'mapping_status': 'current_mapping_unverified_historically' if cik else 'unmatched_manual_review',
            'transport_normalization': 'dot_to_dash' if candidate and key != symbol else 'none',
            'security_identity_verified': False,
        }
        mapped.append(record)
        if cik:
            issuer_tickers.setdefault(cik, []).append(symbol)
    with (OUT / 'issuer_mapping_candidates.csv').open('w', encoding='utf8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(mapped[0]))
        writer.writeheader()
        writer.writerows(mapped)
    queue = []
    for cik, tickers in sorted(issuer_tickers.items()):
        for kind, endpoint in [('companyfacts', 'api/xbrl/companyfacts/'), ('submissions', 'submissions/')]:
            target = RAW / kind / f'CIK{cik:010d}.json'
            target.parent.mkdir(parents=True, exist_ok=True)
            url = f'https://data.sec.gov/{endpoint}CIK{cik:010d}.json'
            item = {'cik': f'{cik:010d}', 'tickers': '|'.join(tickers), 'kind': kind,
                    'url': url, 'target': str(target), 'meta': str(target.with_suffix('.meta.json'))}
            if cik == 320193:
                probe = WORK / f'probe_AAPL_{kind}.json'
                if probe.is_file() and json.loads(probe.read_text(encoding='utf8')).get('cik') == cik:
                    shutil.copy2(probe, target)
                    dump(target.with_suffix('.meta.json'), {
                        **item, 'http_status': 200, 'bytes': target.stat().st_size,
                        'sha256': sha(target), 'retrieved_at_utc': datetime.now(timezone.utc).isoformat(),
                        'source': 'copied verified initial live probe', 'downloaded': True,
                    })
            queue.append(item)
    with (WORK / 'sec_request_queue.csv').open('w', encoding='utf8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(queue[0]))
        writer.writeheader()
        writer.writerows(queue)
    report = {
        'prepared_on': '2026-11-17', 'universe_file': str(universe_path.relative_to(ROOT)),
        'universe_sha256': sha(universe_path), 'source_metadata_file': str(metadata_path.relative_to(ROOT)),
        'source_metadata_sha256': sha(metadata_path), 'universe_tickers': len(mapped),
        'mapped_ticker_candidates': sum(bool(x['cik']) for x in mapped),
        'unique_issuer_candidates': len(issuer_tickers), 'request_targets': len(queue),
        'unmatched_tickers': [x['ticker'] for x in mapped if not x['cik']],
        'raw_directory': str(RAW.relative_to(ROOT)),
        'time_filter_for_normalization': 'period end < 2022-01-01 and filed < 2022-01-01',
        'identity_warning': 'Current CIK metadata supplies candidates; no historical ticker/security linkage is approved.',
        'forbidden_join': 'FB is not matched to a current FB fund or silently aliased to META.',
        'http_policy': '2 workers, at least 750ms sleep after every request; stop new requests after 403/429; no TLS bypass.',
    }
    dump(OUT / 'collection_plan.json', report)
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
