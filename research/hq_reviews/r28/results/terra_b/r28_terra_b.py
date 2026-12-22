"""Учет одного окна и изолированные условные проверки прав R28"""

import base64
import binascii
import builtins
import csv
import hashlib
import io
import sys
import types
from pathlib import Path


HANDOFF = 'research/hq_reviews/r28/inputs/handoff.sha256'
HANDOFF_SHA = '61134279cf31932de731f30dfbe5f8270b40bc38d866ad8743af818cbe2c448f'
R27 = 'research/hq_reviews/r27/results/terra_b'


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


class InputError(ValueError):
    pass


class Bundle:
    """Загрузить закрепленные байты R28 и модули R27 без общих имен импортов"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.pins = {HANDOFF: HANDOFF_SHA}
        self.used, self.cache = {}, {}
        for line in self.read(HANDOFF).decode('utf-8').splitlines():
            sha, path = line.split('  ', 1)
            self._pin(path, sha)
        for row in self.csv('research/hq_reviews/r28/inputs/kit.csv'):
            self._pin(row['path'], row['sha256'])
        self.window = self._module(f'{R27}/window.py', {})
        self.dependency = self._module(f'{R27}/dependency.py', {'window': self.window})
        self.fixtures = self._module(f'{R27}/fixtures.py', {'window': self.window})
        self.catalog = self.window.Catalog(self.root)
        for path, sha in self.catalog.expected.items():
            if path in self.pins and self.pins[path] != sha:
                raise InputError('conflicting_input_hash: ' + path)
        self._catalog_sha = self._catalog_digest()

    def _pin(self, path, sha):
        if path in self.pins and self.pins[path] != sha:
            raise InputError('conflicting_input_hash: ' + path)
        self.pins[path] = sha

    def read(self, path):
        if path not in self.pins or Path(path).is_absolute() or '..' in Path(path).parts:
            raise InputError('unlisted_input: ' + path)
        if path not in self.cache:
            try:
                payload = (self.root / path).read_bytes()
            except OSError as error:
                raise InputError('unavailable_input: ' + path) from error
            if digest(payload) != self.pins[path]:
                raise InputError('input_hash_mismatch: ' + path)
            self.cache[path] = payload
            self.used[path] = self.pins[path]
        return self.cache[path]

    def csv(self, path):
        with io.StringIO(self.read(path).decode('utf-8'), newline='') as source:
            return list(csv.DictReader(source))

    def _module(self, path, imports):
        source = self.read(path)
        module = types.ModuleType('r28_terra_b_' + Path(path).stem)
        module.__file__ = str(self.root / path)
        builtin_import = builtins.__import__

        def exact_import(name, globals=None, locals=None, fromlist=(), level=0):
            if level == 0 and name in imports:
                return imports[name]
            return builtin_import(name, globals, locals, fromlist, level)

        module.__dict__['__builtins__'] = dict(vars(builtins), __import__=exact_import)
        prior_path = sys.path[:]
        try:
            exec(compile(source, path, 'exec'), module.__dict__)
        finally:
            sys.path[:] = prior_path
        return module

    def archive_helpers(self):
        return self._module(f'{R27}/run.py', {'window': self.window, 'dependency': self.dependency,
                                              'fixtures': self.fixtures})

    def input_versions(self):
        return dict(sorted({**self.used, **self.catalog.used}.items()))

    def _catalog_digest(self):
        c = self.catalog
        data = dict(events=[dict(row) for row in c.events], terms=[dict(row) for row in c.terms],
                    cash_checks=[dict(row) for row in c.cash_checks], pfe=[dict(row) for row in c.pfe],
                    windows={key: dict(value) for key, value in c.windows.items()},
                    sessions={key: list(value) for key, value in c.sessions.items()},
                    universe={key: list(value) for key, value in c.universe.items()},
                    calendar_sha256=c.calendar.sha256,
                    calendar_days={key: list(value) for key, value in c.calendar._days.items()})
        return digest(self.window.encode(data))

    def verify_catalog(self):
        try:
            matches = self._catalog_digest() == self._catalog_sha
        except (AttributeError, TypeError, ValueError):
            matches = False
        if not matches:
            raise self.window.Stop('source', 'live_catalog_modified')


def event_key(model, row):
    return (model, row['signal'], row['date'], row['security_id'], row['event_type'], row['date'])


def make_evidence(bundle, key, checkpoint_sha, position_pins, r27_proof_payload):
    """Построить только искусственное свидетельство для теста, не подтверждение счета"""
    w = bundle.window
    inner_sha = w.sha(r27_proof_payload)
    inner = w.pinned_document(r27_proof_payload, inner_sha, 'synthetic_fixture')
    dates = inner.get('possible_dates') if key[4] == 'dividends' else [key[2]]
    if not isinstance(dates, list) or not dates or not isinstance(position_pins, dict):
        raise w.Stop('proof', 'missing_position_hashes')
    hashes = {day: position_pins.get(day) for day in dates}
    if any(not isinstance(sha, str) or len(sha) != 64 for sha in hashes.values()):
        raise w.Stop('proof', 'missing_position_hashes')
    envelope = dict(kind='R28_SYNTHETIC_ZERO_V1', key=list(key), scope='SYNTHETIC',
                    checkpoint_sha256=checkpoint_sha, position_sha256=hashes,
                    evidence_ref='SYNTHETIC_COMPLETE_BOUND_EVIDENCE',
                    r27_proof_b64=base64.b64encode(r27_proof_payload).decode('ascii'), r27_proof_sha256=inner_sha)
    payload = w.encode(envelope)
    return payload, w.sha(payload)


def _unpack_evidence(bundle, key, checkpoint_sha, position_pins, payload, expected_sha):
    w = bundle.window
    doc = w.pinned_document(payload, expected_sha, 'exception_proof')
    required = {'kind', 'key', 'scope', 'checkpoint_sha256', 'position_sha256', 'evidence_ref',
                'r27_proof_b64', 'r27_proof_sha256'}
    if (set(doc) != required or doc['kind'] != 'R28_SYNTHETIC_ZERO_V1' or doc['key'] != list(key)
            or doc['scope'] != 'SYNTHETIC' or doc['checkpoint_sha256'] != checkpoint_sha
            or not isinstance(doc['position_sha256'], dict) or not isinstance(position_pins, dict)):
        raise w.Stop('proof', 'exception_key_scope_or_queue_mismatch', model=key[0], signal=key[1],
                     date=key[2], security_id=key[3])
    w.evidence(doc['evidence_ref'])
    try:
        inner_payload = base64.b64decode(doc['r27_proof_b64'], validate=True)
    except (binascii.Error, ValueError, TypeError) as error:
        raise w.Stop('proof', 'invalid_inner_evidence', model=key[0], signal=key[1], date=key[2], security_id=key[3]) from error
    inner = w.pinned_document(inner_payload, doc['r27_proof_sha256'], 'r27_evidence')
    dates = inner.get('possible_dates') if key[4] == 'dividends' else [key[2]]
    if (not isinstance(dates, list) or not dates or any(not isinstance(day, str) for day in dates)
            or set(doc['position_sha256']) != set(dates)
            or any(doc['position_sha256'].get(day) != position_pins.get(day) or
                   not isinstance(position_pins.get(day), str) or len(position_pins[day]) != 64 for day in dates)):
        raise w.Stop('proof', 'exception_position_pins_mismatch', model=key[0], signal=key[1],
                     date=key[2], security_id=key[3])
    return inner_payload, doc['r27_proof_sha256']


def _record(model, row, asof, checkpoint_sha):
    return dict(model=model, signal=row['signal'], date=row['date'], security_id=row['security_id'],
                event_type=row['event_type'], origin=row['date'], source_status='STOP',
                assessment='NOT_EVALUATED', action='STOP', reason='source_stop_before_quantity',
                asof=asof, queue_sha256=checkpoint_sha, proof_sha256='', actual_cash='UNKNOWN')


def process_window(bundle, model, signal, end, checkpoint_payload, checkpoint_sha,
                   positions_provider, phase_provider, *, position_pins, phase_pins,
                   accept_fixed_tape=False, enable_synthetic_zero=False, proofs=None, proof_pins=None):
    """Одно окно, STOP без снимка, исключения только для искусственной книги"""
    w, dep, cat = bundle.window, bundle.dependency, bundle.catalog
    bundle.verify_catalog()
    if model not in cat.ledger.MODELS or signal not in cat.windows:
        raise w.Stop('window', 'unknown_model_or_signal', model=model, signal=signal)
    doc = w.restore_checkpoint(cat, model, checkpoint_payload, checkpoint_sha)
    scope = doc['scope']
    if accept_fixed_tape is not True:
        raise w.Stop('source', 'fixed_tape_assumption_not_accepted', model=model, signal=signal)
    if enable_synthetic_zero is not False and (enable_synthetic_zero is not True or scope != 'SYNTHETIC'):
        raise w.Stop('window', 'synthetic_exception_not_permitted', model=model, signal=signal)
    if proofs is None:
        proofs = {}
    if proof_pins is None:
        proof_pins = {}
    if not all(isinstance(value, dict) for value in (position_pins, phase_pins, proofs, proof_pins)):
        raise w.Stop('proof', 'invalid_pin_or_proof_inventory', model=model, signal=signal)
    position_pins, phase_pins, proofs, proof_pins = map(dict, (position_pins, phase_pins, proofs, proof_pins))
    days = cat.sessions[signal]
    if end not in days or doc['asof'] < signal or doc['asof'] >= end or (doc['asof'] != signal and doc['asof'] not in days):
        raise w.Stop('window', 'wrong_boundary_or_checkpoint', model=model, signal=signal, date=end)
    active_days = [day for day in days if doc['asof'] < day <= end]
    cp, pin = checkpoint_payload, checkpoint_sha
    events, terms, conditions = [], [], []
    source_coverage = 'SYNTHETIC_ONLY' if scope == 'SYNTHETIC' else 'UNKNOWN_REAL_WORLD_COMPLETENESS'

    def safe_positions(day):
        try:
            value = positions_provider(day)
            bundle.verify_catalog()
            return value
        except w.Stop:
            raise
        except Exception as error:
            raise w.Stop('positions', 'position_provider_error', model=model, signal=signal, date=day,
                         error_type=type(error).__name__) from error

    def safe_phase(day):
        try:
            value = phase_provider(day)
            bundle.verify_catalog()
            return value
        except w.Stop:
            raise
        except Exception as error:
            raise w.Stop('trade_phase', 'phase_provider_error', model=model, signal=signal, date=day,
                         error_type=type(error).__name__) from error

    def stopped(current, records, reason, detail=None):
        blocked = [rec for rec in records if rec['action'] == 'STOP']
        for rec in records:
            if rec['action'] == 'SKIP_NEW_ACCRUAL_CONDITIONAL':
                rec['action'] = 'NOT_APPLIED_DAY_STOP'
        stop = dict(model=model, signal=signal, date=current, security_id='', action='window', reason=reason)
        if records:
            stop.update(security_id=blocked[0]['security_id'] if len(blocked) == 1 else '',
                        action='source_or_dependency',
                        blocking_keys=[{name: rec[name] for name in ('model', 'signal', 'date', 'security_id',
                                                                     'event_type', 'origin')} for rec in blocked])
        if detail:
            stop.update(detail)
        return dict(status='STOP', checkpoint=None, checkpoint_sha256=None, events=events, event_terms=terms,
                    conditions=conditions + records, last_closed_date=w.pinned_document(cp, pin, 'checkpoint')['asof'],
                    stop=stop,
                    source_completeness=source_coverage, actual_cash_available='UNKNOWN')

    for day in active_days:
        rows = cat.source_rows(signal, day)
        failed = []
        for row in rows:
            try:
                w.base_gate(row)
            except w.Stop:
                failed.append(row)
        records = [_record(model, row, w.pinned_document(cp, pin, 'checkpoint')['asof'], pin) for row in failed]
        if failed and enable_synthetic_zero is not True:
            return stopped(day, records, 'source_stop_before_quantity')

        for row, rec in zip(failed, records):
            identity = (row['date'], row['security_id'], row['event_type'])
            copies = [r for r in cat.events if (r['date'], r['security_id'], r['event_type']) == identity]
            try:
                normalized = [w.ledger_event(r, cat.windows[r['signal']]['end'], scope) for r in copies]
                cat.ledger._eligible_events(day, normalized)
            except (w.Stop, cat.ledger.Stop, KeyError, ValueError) as error:
                rec['reason'] = 'source_copy_conflict: ' + str(error)
                continue
            key = event_key(model, row)
            proof, proof_sha = proofs.get(key), proof_pins.get(key)
            rec['proof_sha256'] = proof_sha if isinstance(proof_sha, str) else ''
            if proof is None or proof_sha is None:
                rec['reason'] = 'missing_independent_proof'
                continue
            try:
                inner_proof, inner_sha = _unpack_evidence(bundle, key, pin, position_pins, proof, proof_sha)
                if row['event_type'] == 'dividends' and row['cash_failure'] == 'True' and row['basis_failure'] == 'False':
                    assessment = dep.cash_dependency(cat, model, signal, day, row['security_id'], cp, pin,
                                                     inner_proof, inner_sha, safe_positions, position_pins)
                    rec['assessment'] = assessment['decision']
                    rec['action'] = 'SKIP_NEW_ACCRUAL_CONDITIONAL'
                    rec['reason'] = 'synthetic_complete_zero_only'
                elif row['event_type'] == 'splits' and row['security_id'] == dep.PFE:
                    payload, _ = safe_positions(day)
                    position_sha = position_pins.get(day) if isinstance(position_pins, dict) else None
                    assessment = dep.pfe_dependency(cat, model, day, cp, pin, payload, position_sha, inner_proof, inner_sha)
                    rec['assessment'] = assessment['decision']
                    rec['reason'] = 'basis_event_not_new_accrual'
                else:
                    rec['reason'] = 'unsupported_source_stop'
            except (w.Stop, cat.ledger.Stop, KeyError, OSError, TypeError, ValueError) as error:
                rec['reason'] = 'dependency_stop: ' + str(error)
        if any(rec['action'] != 'SKIP_NEW_ACCRUAL_CONDITIONAL' for rec in records):
            return stopped(day, records, 'one_or_more_dependencies_stopped')

        removed = {(row['date'], row['security_id'], row['event_type']) for row in failed}
        tape = [dict(row) for row in cat.events if (row['date'], row['security_id'], row['event_type']) not in removed]
        result = w.process_window(cat, model, signal, day, cp, pin, safe_positions, safe_phase,
                                  position_pins=position_pins, phase_pins=phase_pins,
                                  synthetic_rows=tape if scope == 'SYNTHETIC' else None,
                                  accept_fixed_tape=scope != 'SYNTHETIC')
        if result['status'] != 'CONDITIONAL':
            reason = result['stop'].get('reason', 'r27_window_stop')
            return stopped(day, records, reason, result['stop'])
        cp, pin = result['checkpoint'], w.sha(result['checkpoint'])
        events.extend(result['events'])
        terms.extend(result['event_terms'])
        conditions.extend(records)
    return dict(status='CONDITIONAL', checkpoint=cp, checkpoint_sha256=pin, events=events, event_terms=terms,
                conditions=conditions, last_closed_date=end, stop={}, source_completeness=source_coverage,
                actual_cash_available='UNKNOWN')
