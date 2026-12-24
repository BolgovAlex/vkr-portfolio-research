"""Сборка условий по отдельным сессиям без прохода счета"""

import builtins
import csv
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import types
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

R32 = 'research/hq_reviews/r32'
HANDOFF = f'{R32}/inputs/handoff.sha256'
HANDOFF_SHA = 'c76b569774b2c6a8995ba637cb356e23e16c56075122fdeb6739923a028264b4'
KIT = f'{R32}/inputs/kit.csv'
MANIFEST = f'{R32}/source_days.csv'
MANIFEST_SHA = '42409eeb182286f75e16ae873ee6438e0e73b10e2b0fb550a5f613c44accf45c'
PREPARE = f'{R32}/source_days.py'
PREPARE_SHA = '4bc53a9606a066fb5f931c644d9eadcdd36a8bf11e92022968ee0569b1ba0b7b'
SLOTS = 'research/hq_reviews/r29/inputs/slots.csv'
DEPENDENCIES = 'research/hq_reviews/r31/results/terra_b/output/dependencies.csv'
TEST_ONLY = 'research/hq_reviews/r31/results/terra_b/output/test_only.csv'
POLICY = 'research/hq_reviews/r31/results/terra_b/policy.py'
TEST_PACK = 'research/hq_reviews/r31/results/sol_2/source.py'
TEST_FIXTURES = 'research/hq_reviews/r29/results/terra_b/fixtures29.py'
PFE = 'CUSIP.717081103'
T = 'CUSIP.00206R102'
DTE = 'CUSIP.233331107'
MRK = 'CUSIP.58933Y105'
VRSK = 'CUSIP.92345Y106'
GIS = 'CUSIP.370334104'
VZ = 'CUSIP.92343V104'
ED = 'CUSIP.209115104'


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def index(items, fields):
    out = {}
    for row in items:
        key = tuple(row[name] for name in fields)
        require(key not in out, 'duplicate_key:' + '|'.join(key))
        out[key] = row
    return out


class Pins:
    """Только входы, закрепленные описью и стартовой ревизией"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.pins = {HANDOFF: HANDOFF_SHA, MANIFEST: MANIFEST_SHA, PREPARE: PREPARE_SHA}
        self.used = {}
        for line in self.read(HANDOFF).decode('utf-8').splitlines():
            digest, path = line.split('  ', 1)
            self.pin(path, digest)
        for row in self.csv(KIT):
            self.pin(row['path'], row['sha256'])

    def pin(self, path, digest):
        require(isinstance(path, str) and not Path(path).is_absolute() and '..' not in Path(path).parts,
                'invalid_pin_path')
        require(isinstance(digest, str) and len(digest) == 64 and all(c in '0123456789abcdef' for c in digest),
                'invalid_pin_hash')
        require(path not in self.pins or self.pins[path] == digest, 'conflicting_pin:' + path)
        self.pins[path] = digest

    def read(self, path):
        path = str(path)
        require(path in self.pins, 'unlisted_input:' + path)
        raw = (self.root / path).read_bytes()
        require(sha(raw) == self.pins[path], 'input_hash_mismatch:' + path)
        self.used[path] = self.pins[path]
        return raw

    def csv(self, path):
        with io.StringIO(self.read(path).decode('utf-8'), newline='') as stream:
            reader = csv.DictReader(stream, strict=True)
            require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), 'invalid_csv_header')
            rows = list(reader)
            require(all(None not in row and None not in row.values() for row in rows), 'invalid_csv_row')
            return rows


def load_own_module(root):
    path = root / R32 / 'results/terra_b/terms.py'
    spec = importlib.util.spec_from_file_location('r32_terra_b_terms', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepare_inputs(pins):
    """Выполнить закрепленный prepare с локальными техническими утилитами"""
    def rows(name):
        path = Path(name)
        if path.is_absolute():
            path = path.resolve().relative_to(pins.root)
        return pins.csv(str(path))

    def check(value, *parts):
        if not value:
            raise ValueError(parts)

    def no_emit(*args):
        raise ValueError('emit_not_used_in_preparation')

    helpers = types.SimpleNamespace(ROOT=pins.root, rows=rows, emit=no_emit,
                                    index=index, digest=sha, require=check)
    contract = types.SimpleNamespace(encode=encode)
    real_import = builtins.__import__

    def exact_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 0 and name == 'research.hq_reviews.r31.chain':
            return helpers
        if level == 0 and name == 'research.hq_reviews.r31.results.astra.contract':
            return contract
        return real_import(name, globals, locals, fromlist, level)

    raw = pins.read(PREPARE)
    module = types.ModuleType('r32_confined_source_days')
    module.__file__ = str(pins.root / PREPARE)
    module.__dict__['__builtins__'] = dict(vars(builtins), __import__=exact_import)
    saved_path = sys.path[:]
    try:
        exec(compile(raw, PREPARE, 'exec'), module.__dict__)
        return list(module.prepare())
    finally:
        sys.path[:] = saved_path


def write(path, rows):
    require(rows and all(tuple(row) == tuple(rows[0]) for row in rows), 'inconsistent_output:' + path.name)
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def source_control(prepared, manifest):
    keys = ('signal', 'date')
    expected = index(manifest, keys)
    require(len(prepared) == len(expected) == 35, 'unexpected_manifest_count')
    actual = index([{key: str(value) for key, value in row.items()} for row, _ in prepared], keys)
    require(actual == expected, 'prepared_manifest_mismatch')
    for row, raw in prepared:
        require(sha(raw) == row['source_sha256'], 'prepared_day_hash_mismatch')
        document = json.loads(raw)
        require(encode(document) == raw and (document['signal'], document['date']) ==
                (row['signal'], row['date']) and len(document['events']) == int(row['records']),
                'prepared_day_schema_mismatch')


def no_file_reads(provider, slot, date, data, pin):
    def denied(*args, **kwargs):
        raise AssertionError('provider_attempted_file_read')
    with patch('builtins.open', denied), patch.object(Path, 'open', denied):
        return provider(slot, date, data, pin)


def analyze(prepared, slots, provider, work):
    rows, results = [], {}
    for number, (entry, raw) in enumerate(prepared):
        signal, date = entry['signal'], entry['date']
        slot = slots[(signal,)]
        directory = work / str(number)
        directory.mkdir()
        day_path = directory / 'day.json'
        day_path.write_bytes(raw)
        require([item.name for item in directory.iterdir()] == ['day.json'], 'not_one_file_per_day')
        day = day_path.read_bytes()
        result = no_file_reads(provider.provide, slot, date, day, entry['source_sha256'])
        require(set(result) == {'terms', 'blocked'} and isinstance(result['terms'], bytes)
                and isinstance(result['blocked'], list), 'bad_provider_result')
        packet = json.loads(result['terms'])
        require(encode(packet) == result['terms'] and set(packet) ==
                {'signal', 'date', 'authorization', 'scope', 'complete', 'terms'}
                and packet['signal'] == signal and packet['date'] == date
                and packet['scope'] == 'SOURCE' and packet['complete'] is True
                and packet['authorization'] == 'NOT_GRANTED', 'bad_terms_packet')
        for term in packet['terms']:
            require(set(term) == {'security_id', 'origin', 'known_on', 'planned', 'per_share'}
                    and term['origin'] == term['known_on'] == date, 'bad_day_term')
        source = json.loads(day)['events']
        require(len(packet['terms']) + len(result['blocked']) == len(source), 'lost_day_event')
        require(not result['blocked'] or all(isinstance(item, tuple) and len(item) == 2 for item in result['blocked']),
                'bad_blocked_keys')
        status = 'STOP' if result['blocked'] else ('COMPLETE_EMPTY' if not source else 'CONDITIONAL')
        row = dict(signal=signal, date=date, example=entry['example'], source_records=len(source),
                   admitted_records=len(packet['terms']), blocked_records=len(result['blocked']),
                   source_sha256=entry['source_sha256'], terms_sha256=sha(result['terms']), status=status,
                   reason='source_stop_before_quantity' if result['blocked'] else '',
                   admitted_keys='|'.join(t['security_id'] for t in packet['terms']),
                   blocked_keys='|'.join(sid + ':' + kind for sid, kind in result['blocked']),
                   publication_time='UNKNOWN', actual_credit='UNKNOWN', cash_available='UNKNOWN',
                   authorization='NOT_GRANTED', input_isolation='ONE_FILE_PER_SESSION')
        rows.append(row)
        results[(signal, date)] = (slot, day_path, entry['source_sha256'], result)
    require(len(rows) == 35 and sum(r['source_records'] for r in rows) == 33
            and sum(r['admitted_records'] for r in rows) == 19
            and sum(r['blocked_records'] for r in rows) == 14
            and sum(r['source_records'] == 0 for r in rows) == 17, 'coverage_mismatch')
    return rows, results


def verify_special(provider, results):
    june = results[('2020-05-29', '2020-06-12')][3]
    june_terms = json.loads(june['terms'])['terms']
    require(june['blocked'] == [(DTE, 'dividends'), (MRK, 'dividends')]
            and june_terms == [dict(security_id=VRSK, origin='2020-06-12', known_on='2020-06-12',
                                   planned='2020-06-30', per_share='0.27')], 'june_case_mismatch')
    october = results[('2020-09-30', '2020-10-08')][3]
    require(october['blocked'] == [(T, 'dividends')]
            and [r['security_id'] for r in json.loads(october['terms'])['terms']] == [GIS, VZ], 't_case_mismatch')
    pfe = results[('2020-10-30', '2020-11-17')][3]
    require(pfe['blocked'] == [(PFE, 'splits')]
            and [r['security_id'] for r in json.loads(pfe['terms'])['terms']] == [ED], 'pfe_case_mismatch')
    slot = results[('2020-09-30', '2020-10-08')][0]
    try:
        no_file_reads(provider.provide, slot, '2020-10-09', b'', '')
    except provider.TermsStop as error:
        require(error.reason == 'source_day_not_in_manifest' and error.status == 'STOP', 't_absence_wrong_reason')
    else:
        raise ValueError('unregistered_t_day_was_accepted')
    return [dict(case='t_alternative_not_in_manifest', signal=slot['signal'], date='2020-10-09',
                 input='NO_DOCUMENT_NO_PIN', status='STOP',
                 reason='source_day_not_in_manifest', publication_time='UNKNOWN', cash_available='UNKNOWN')]


def isolation(provider, results):
    removed = 0
    for (_, date), (_, path, _, _) in results.items():
        if date > '2020-01-31':
            path.unlink()
            removed += 1
    signal, date = '2019-12-31', '2020-01-31'
    slot, path, pin, saved = results[(signal, date)]
    again = no_file_reads(provider.provide, slot, date, path.read_bytes(), pin)
    require(again == saved and removed == 14, 'future_file_isolation_failed')
    return [dict(case='jan31_after_removing_later_day_files', signal=signal, date=date,
                 later_day_files_removed=removed, current_file_present='YES', provider_file_reads='NONE',
                 preparation='PINNED_SOURCE_DAYS_CONFINED_CSV_AND_ENCODE_HELPERS',
                 result='PASS', scope='PROVIDER_ONLY', publication_time='UNKNOWN')]


def pfe_old_right(pins, provider, slot, source_day, source_sha):
    terms = [row for row in pins.csv(DEPENDENCIES)
             if (row['signal'], row['date'], row['security_id']) == ('2020-10-30', '2020-11-17', PFE)]
    examples = [row for row in pins.csv(TEST_ONLY) if row['scenario'] == 'pfe_positive_old_right']
    require(len(terms) == len(examples) == 1, 'pfe_evidence_missing_or_duplicate')
    term, example = terms[0], examples[0]
    require((term['old_right_origin'], term['old_right_per_prior_share'], term['old_right_planned'],
             term['candidate_known_by_event'], term['actual_credit'], term['available_cash']) ==
            ('2020-11-05', '0.38', '2020-12-01', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN')
            and example['scope'] == 'TEST_ONLY' and example['old_rights_scope'] == 'SYNTHETIC',
            'pfe_prior_terms_mismatch')
    old = json.loads(example['old_open_rights'])
    require(len(old) == 1 and (old[0]['security_id'], old[0]['origin'], old[0]['quantity_before'],
                               old[0]['amount_usd'], old[0]['scheduled_date']) ==
            (PFE, '2020-11-05', 2, '0.76', '2020-12-01')
            and Decimal(old[0]['amount_usd']) == Decimal(term['old_right_per_prior_share']) * 2,
            'pfe_prior_example_mismatch')
    source = pins.read(POLICY)
    module = types.ModuleType('r32_pinned_r31_terra_b_policy')
    module.__file__ = str(pins.root / POLICY)
    exec(compile(source, POLICY, 'exec'), module.__dict__)
    context = module.Context(pins.root)
    bundle = context.prior.bundle
    cat, w = bundle.catalog, bundle.window
    fixture = bundle.fixtures.synthetic_right(cat, '2020-10-30', '2020-11-05', '2020-11-16',
                                              PFE, '0.38', '2020-12-01', 2)
    queue = fixture['checkpoint']
    expected = example['queue_sha256']
    require(sha(queue) == expected, 'pfe_saved_queue_hash_mismatch')
    restored = w.restore_checkpoint(cat, 'H', queue, expected)
    matches = [r for r in restored['ledger_state']['rights']
               if r['security_id'] == PFE and r['origin'] == '2020-11-05' and r['status'] == 'OPEN']
    require(restored['scope'] == 'SYNTHETIC' and restored['asof'] == '2020-11-16' and len(matches) == 1
            and matches[0]['amount_usd'] == '0.76' and matches[0]['scheduled_date'] == '2020-12-01',
            'pfe_full_queue_mismatch')
    result = no_file_reads(provider.provide, slot, '2020-11-17', source_day, source_sha)
    require((PFE, 'splits') in result['blocked'] and sha(queue) == expected, 'pfe_block_or_queue_changed')
    for path, digest in context.input_versions().items():
        require(path in pins.pins and pins.pins[path] == digest, 'pfe_input_pin_mismatch:' + path)
        pins.used[path] = digest
    return [dict(case='pfe_existing_right_untouched', scope='SYNTHETIC_TEST_ONLY', model='H',
                 previous_date='2020-11-16', event_date='2020-11-17', security_id=PFE,
                 prior_origin='2020-11-05', prior_shares=2, candidate_per_share='0.38',
                 prior_amount='0.76', candidate_planned='2020-12-01', queue_sha_before=expected,
                 queue_sha_after=sha(queue), queue_control='R31_PINNED_SYNTHETIC_EXAMPLE',
                 new_day_source_sha256=source_sha, blocked='PFE:splits', account_action='STOP',
                 new_account_snapshot='NOT_ISSUED', publication_time='UNKNOWN',
                 actual_credit='UNKNOWN', cash_available='UNKNOWN')]


def main(root, output):
    root = Path(root).resolve()
    require(Path(__file__).resolve().parents[5] == root, 'repository_root_mismatch')
    pins = Pins(root)
    # Эти два исходных модуля используются отдельными тестами интерфейса
    pins.read(TEST_PACK)
    pins.read(TEST_FIXTURES)
    manifest = pins.csv(MANIFEST)
    slot_rows = pins.csv(SLOTS)
    slots = index((row for row in slot_rows if row['path'] == 'nominal' and row['model'] == 'H'), ('signal',))
    provider = load_own_module(root)
    require(provider.MANIFEST_SHA == MANIFEST_SHA and provider.SLOTS_SHA == pins.pins[SLOTS], 'provider_pin_mismatch')
    prepared = prepare_inputs(pins)
    source_control(prepared, manifest)
    with tempfile.TemporaryDirectory(prefix='r32_terra_b_days_') as folder:
        days = Path(folder)
        rows, results = analyze(prepared, slots, provider, days)
        negative = verify_special(provider, results)
        slot, path, source_sha, _ = results[('2020-10-30', '2020-11-17')]
        old = pfe_old_right(pins, provider, slot, path.read_bytes(), source_sha)
        boundary = isolation(provider, results)
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    write(out / 'terms.csv', rows)
    write(out / 'negative.csv', negative)
    write(out / 'isolation.csv', boundary)
    write(out / 'old_right.csv', old)
    write(out / 'input_versions.csv', [dict(path=p, sha256=v) for p, v in sorted(pins.used.items())])
    files = sorted(path for path in out.iterdir() if path.is_file() and path.name != 'output.sha256')
    (out / 'output.sha256').write_text(''.join(f'{sha(path.read_bytes())}  {path.name}\n' for path in files), encoding='utf-8')
    print('PASS: 35 сессий, 33 строки, 19 условных и 14 STOP, 17 пустых дней, PFE право сохранено')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT OUTPUT_DIRECTORY')
    main(sys.argv[1], sys.argv[2])
