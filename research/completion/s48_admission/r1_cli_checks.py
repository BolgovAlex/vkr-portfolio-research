"""Проверки импорта S48-R1 через CLI на временных синтетических записях."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from . import synthetic


ROOT = Path(__file__).resolve().parents[3]
RESULT = Path(__file__).with_name('result')
MODULE = 'research.completion.s48_admission.run'
SIGNAL = '2023-09-29'
ENTRY = '2023-10-02'
EXIT = '2023-11-01'
SECURITY = 'CUSIP.001055102'
PUBLIC_ISSUE = 'U0001'


def snapshot(directory):
    return {path.name: sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.iterdir()) if path.is_file()}


def packaged(folder, market_rows):
    folder.mkdir()
    bundle = synthetic.bind_primary({'markets': market_rows})
    records = bundle.pop('primary_records')
    primary = folder / 'primary.json'
    body = json.dumps(records, ensure_ascii=False, sort_keys=True).encode()
    primary.write_bytes(body)
    bundle['primary_sources'] = [{'file': primary.name, 'sha256': sha256(body).hexdigest()}]
    payload = folder / 'confirmations.json'
    body = json.dumps(bundle, ensure_ascii=False, sort_keys=True).encode()
    payload.write_bytes(body)
    return payload, sha256(body).hexdigest()


def cli(common, payload, fingerprint, output, *, check=False):
    args = [*common, '--confirmations', str(payload), '--confirmations-sha256', fingerprint, '--out', str(output)]
    if check:
        args.append('--check')
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=300)


def expect_rejection(common, folder, market_rows, reason):
    payload, fingerprint = packaged(folder, market_rows)
    out = folder / 'out'
    result = cli(common, payload, fingerprint, out)
    assert result.returncode > 0, f'Ожидался отказ, exit={result.returncode}: {result.stdout} {result.stderr}'
    failure = result.stderr.strip().splitlines()[-1]
    assert failure == f'ValueError: {reason}', failure
    assert not out.exists(), f'При отказе создан каталог {out}'
    return {'reason': reason, 'confirmation_sha256': fingerprint, 'out_created': False}


def market_print(session):
    row = synthetic.market(SIGNAL, SECURITY, session)
    # Основная площадка AFL по октябрьскому реестру - NYSE (XNYS).
    row.update(venue='XNYS', print_at=f'{session}T16:00:01-04:00', status_at=f'{session}T15:59:59-04:00')
    return row


def rejections(common, folder):
    incomplete = {'signal': SIGNAL, 'issue': SECURITY, 'session': ENTRY,
                  'trade_status': 'not_halted', 'correction_chain': 'confirmed',
                  'source': synthetic.reference('unrelated-status', 'CUSIP.002824100', ENTRY)}
    return {
        'incomplete': expect_rejection(common, folder / 'incomplete', [incomplete],
                                       'Неполная запись принта, статуса и исправлений'),
        'conflicting_trade': expect_rejection(common, folder / 'conflict', [market_print(ENTRY)],
                                              'Конфликт подтвержденного ID принта'),
    }


def session_delta(out):
    seen = {}
    filename = 'sessions.csv.gz'
    with gzip.open(RESULT / filename, 'rt', encoding='utf-8-sig', newline='') as baseline:
        with gzip.open(out / filename, 'rt', encoding='utf-8-sig', newline='') as revised:
            for old, new in zip(csv.DictReader(baseline), csv.DictReader(revised), strict=True):
                if old == new:
                    continue
                assert (old['signal'], old['issue']) == (SIGNAL, PUBLIC_ISSUE), (old, new)
                day = old['session']
                assert day == new['session'] and day not in seen, (old, new)
                changed = {key for key, value in old.items() if new[key] != value}
                if day == ENTRY:
                    assert changed == {'crossstats'}, changed
                    assert (old['crossstats'], new['crossstats']) == ('False', 'True')
                    assert new['market_print'] == 'observed' and new['market_source'] == old['market_source']
                else:
                    assert day == EXIT, day
                    assert changed <= {'market_print', 'trade_status', 'corrections', 'market_source',
                                       'correction_source', 'correction_for_close_observed', 'reasons'}, changed
                    assert (old['market_print'], new['market_print']) == ('unverified', 'observed')
                    assert new['trade_status'] == 'not_halted' and new['corrections'] == 'confirmed'
                    assert new['market_source'] == market_print(EXIT)['source'] and new['crossstats'] == old['crossstats']
                    reasons = set(new['reasons'].split('|'))
                    assert {'dated_issue_identity_unverified', 'order_plan_unverified'} <= reasons, reasons
                    assert not {'market_print_unverified', 'trade_status_unverified', 'correction_chain_unverified'} & reasons
                seen[day] = sorted(changed)
    assert seen.keys() == {ENTRY, EXIT}, seen
    return seen


def acceptance(common, folder):
    volume = {'signal': SIGNAL, 'issue': SECURITY, 'session': ENTRY, 'crossstats': True,
              'crossstats_ref': synthetic.reference('crossstats', SECURITY, ENTRY), 'crossstats_volume': 321}
    payload, fingerprint = packaged(folder, [volume, market_print(EXIT)])
    out = folder / 'out'
    result = cli(common, payload, fingerprint, out)
    assert result.returncode == 0, result.stderr
    receipt = json.loads((out / 'receipt.json').read_bytes())
    assert receipt['extra_evidence_sha256'] == fingerprint, receipt['extra_evidence_sha256']
    assert (receipt['intervals'], receipt['admitted_intervals'], receipt['strict_paths'],
            receipt['account_complete_intervals']) == (48, 0, 0, 0)
    changed = session_delta(out)
    published = snapshot(out)
    recheck = cli(common, payload, fingerprint, out, check=True)
    assert recheck.returncode == 0, recheck.stderr
    assert snapshot(out) == published, 'Повтор с --check изменил дополнительные результаты'
    return {'confirmation_sha256': fingerprint, 'receipt_sha256': published['receipt.json'],
            'changed_fields_by_session': changed, 'admitted_intervals': 0, 'check': recheck.stdout.strip()}


def run(transfer, cta_dirs):
    common = [sys.executable, '-B', '-m', MODULE, '--transfer', str(transfer)]
    for directory in cta_dirs:
        common.extend(('--cta', str(directory)))

    frozen = snapshot(RESULT)
    with TemporaryDirectory(prefix='s48-r1-cli-') as name, ThreadPoolExecutor(max_workers=2) as workers:
        folder = Path(name)
        rejected = workers.submit(rejections, common, folder)
        accepted = workers.submit(acceptance, common, folder / 'accepted')
        results = rejected.result() | {'valid_supplement': accepted.result()}
    assert snapshot(RESULT) == frozen, 'Исходный выпуск изменился после CLI'
    results['frozen_result_unchanged'] = True
    results['frozen_receipt_sha256'] = frozen['receipt.json']
    return results


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--transfer', type=Path, required=True)
    parser.add_argument('--cta', type=Path, action='append', default=[])
    args = parser.parse_args()
    print(json.dumps(run(args.transfer, args.cta), ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
