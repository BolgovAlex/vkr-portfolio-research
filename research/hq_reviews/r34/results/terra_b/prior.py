"""Проверка старых прав на границе R34 без движения счетов"""

import builtins
import csv
import hashlib
import importlib
import io
import json
import sys
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path


HANDOFF = 'research/hq_reviews/r34/inputs/handoff.sha256'
HANDOFF_SHA = '8f64a38a7e7cb37408bd8d3fcc8863b6bd6a7afb5dca50bbf3892084f6fee9fa'
KIT = 'research/hq_reviews/r34/inputs/kit.csv'
NEXT = 'research/hq_reviews/r34/inputs/next.csv'
OPENING, NEXT_SESSION = '2020-02-28', '2020-03-02'
FE, FE_ORIGIN, FE_PLANNED = 'CUSIP.337932107', '2020-02-06', '2020-03-01'
OWN_DIRECTORY = 'research/hq_reviews/r34/results/terra_b/'

# Ревизия 0866326196de62412b2595cd2d43b952703192c6, файлы вне описи R34
EXTRA_PINS = {
    'research/hq_reviews/r25/results/astra/forecasts.csv': 'cd0729ed095e47503c70d44305919d66d70de1eedcdcf9f7662bce767a741cb3',
    'research/hq_reviews/r25/results/astra/intervals.csv': 'd92dd90b4da2787ad61c36a3abb415ab914508d97c35fb292efbc9ea280e930a',
    'research/hq_reviews/r25/results/astra/matrices.csv': '19faba7a2f23a36af84c7f6f547bb4f25b7c5c23b8c53f14dfe84a9e23c9ad29',
    'research/hq_reviews/r25/results/astra/matrices/2020-02-28_boosted_market_once.csv': '67072a0def731349548d2704c2abee46f28c8913c78550559c3e884f26302acb',
    'research/hq_reviews/r25/results/astra/matrices/2020-02-28_boosted_market_separate.csv': 'b582220402cf3351f30d6ec11f217b1eb7ea9d66c14deacddadeadaadf7572c6',
    'research/hq_reviews/r25/results/astra/matrices/2020-02-28_history_once.csv': '7ef2eea5b90100fe92f411e2f392ad7fa06ea876bc50daa1eec89fb94e4fb04c',
    'research/hq_reviews/r25/results/astra/matrices/2020-02-28_history_separate.csv': '1da10168310868cfe5d6d36d92f971cdb2ebff00e26b8342123dc2dc9822d096',
    'research/hq_reviews/r26/inputs/windows.csv': '08a077586814da5c9b67a6fc75a6e81ef163845b81ea2e4652d63165ddcfdc41',
    'research/hq_reviews/r26/results/astra/inputs.json': '9c1b22e88d1032b1eb5bbe3f3136e0f4dfe420991db11594d064e30f1b16da3a',
    'research/hq_reviews/r27/results/astra/boundary.py': 'b055c2ac3e6608ea4ec7e429aa1040e4416b6e1d80634fb42a6975a4d7d6eb86',
    'research/hq_reviews/r27/results/astra/kelly.py': '5b652525b0c0e42389b9528dabed9a58df4f0be36a90b805837d5189ab62c81e',
    'research/hq_reviews/r27/results/astra/sources.py': '962f8e47eca2eb8f2e34ca6dc104acf9ac3355e8d840dedc590df83e574d7320',
    'research/hq_reviews/r27/results/sol_1/manifest.json': 'b66c4adc0508bee73a952c20a8e61f13b0b68e407a7683c47008b323a5a0f27f',
    'research/hq_reviews/r27/results/sol_1/worker.py': '3a0fe675d4f4545eb2e63d2b0209c7807368dbaf540c7f725f5bdac58fbbfe98',
    'research/hq_reviews/r28/results/astra/inputs.json': 'c7b5914f6b70cf1c439816b4bd5c1add50ce00cd281145a308f1790156d963f6',
    'research/hq_reviews/r28/results/sol_1/manifest.json': 'df4d8e32ece9b278342bfdcff34de3ca6a7254bb2874fab0e1a82db07aa67695',
    'research/hq_reviews/r29/results/astra/inputs.json': 'cbc511472f1adac5350875f63c0a0f6b85794bcb23e6dfb7febe6d503f3918fd',
    'research/hq_reviews/r29/results/sol_1/manifest.json': 'eefa7044a9fcf8e21482300b7bfd2979ab99a11b54bf04285168711258844bc2',
    'research/hq_reviews/r29/results/sol_2/input_pins.json': 'be6a5ba94ac7c03f2ecff60dfbc208927ae154f35bd220a24bebeba79fdef0b0',
    'research/hq_reviews/r34/boundary.py': '953efbc8fd455be93ebaae163cca548ceaec73e30ef942bc83f493c2e5ff55ab',
    'research/hq_reviews/r34/ledger.py': '1f74fce206cd933816bf4e6f62b7a631b01c5f246a99c3484d56d6a9ff415241',
}

# Входы, которые старые модули читают только при первом импорте
IMPORT_INPUTS = (
    'research/hq_reviews/r26/results/terra_a/engine.py',
    'research/hq_reviews/r27/inputs/settlement.csv',
    'research/hq_reviews/r27/results/astra/boundary.py',
    'research/hq_reviews/r27/results/sol_1/worker.py',
    'research/hq_reviews/r28/results/astra/inputs.json',
    'research/hq_reviews/r28/results/terra_b/output/gates.csv',
    'research/hq_reviews/r29/inputs/conditions.csv',
    'research/hq_reviews/r29/inputs/dependencies.csv',
    'research/hq_reviews/r29/results/astra/inputs.json',
    'research/hq_reviews/r29/results/sol_2/input_pins.json',
    'research/hq_reviews/r29/results/terra_a/prices.py',
    'research/hq_reviews/r29/results/terra_b/fixtures29.py',
    'research/hq_reviews/r30/events.py',
    'research/hq_reviews/r30/results/astra/check_math.py',
    'research/hq_reviews/r30/results/astra/inputs.json',
    'research/hq_reviews/r30/results/sol_2/input_pins.json',
    'research/hq_reviews/r31/results/astra/inputs.json',
    'research/hq_reviews/r31/results/sol_2/input_pins.json',
    'research/hq_reviews/r31/results/sol_2/replay.py',
    'research/hq_reviews/r32/results/sol_2/input_pins.json',
    'research/hq_reviews/r32/results/terra_b/terms.py',
    'research/hq_reviews/r32/source_days.csv',
    'research/hq_reviews/r33/inputs/balances.csv',
    'research/hq_reviews/r33/inputs/february.csv',
    'research/hq_reviews/r33/inputs/handoff.sha256',
    'research/hq_reviews/r33/results/sol_2/input_pins.json',
)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


class Pins:
    """Зафиксированные входы и проверка каждого чтения подготовленных модулей"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.expected = {HANDOFF: HANDOFF_SHA, **EXTRA_PINS}
        self.used = {}
        for line in self.read(HANDOFF).decode('utf-8').splitlines():
            digest, path = line.split('  ', 1)
            self.pin(path, digest)
        for row in self.csv(KIT):
            self.pin(row['path'], row['sha256'])

    def pin(self, path, digest):
        require(isinstance(path, str) and path and not Path(path).is_absolute() and '..' not in Path(path).parts,
                'invalid_pin_path')
        require(len(digest) == 64 and all(c in '0123456789abcdef' for c in digest), 'invalid_pin_sha')
        require(path not in self.expected or self.expected[path] == digest, 'conflicting_pin:' + path)
        self.expected[path] = digest

    def verify(self, path, opener=io.open):
        path = str(path)
        require(path in self.expected, 'unlisted_input:' + path)
        try:
            with opener(self.root / path, 'rb') as stream:
                digest = sha(stream.read())
        except OSError as error:
            raise ValueError('unavailable_input:' + path) from error
        require(digest == self.expected[path], 'input_hash_mismatch:' + path)
        self.used[path] = digest
        return digest

    def read(self, path):
        self.verify(path)
        return (self.root / path).read_bytes()

    def csv(self, path):
        return list(csv.DictReader(io.StringIO(self.read(path).decode('utf-8'), newline='')))

    @contextmanager
    def track(self):
        """Проверка файлов внутри boundary и R30, без изменения исходных модулей"""
        old_open, old_io = builtins.open, io.open

        def verify_path(file, args, kwargs):
            mode = args[0] if args else kwargs.get('mode', 'r')
            if not isinstance(mode, str) or not ('r' in mode or '+' in mode):
                return
            try:
                path = Path(file).resolve()
                relative = path.relative_to(self.root).as_posix()
            except (TypeError, ValueError, OSError):
                return
            if relative.startswith('research/') and not relative.startswith(OWN_DIRECTORY):
                self.verify(relative, old_io)

        def wrapped_open(file, *args, **kwargs):
            verify_path(file, args, kwargs)
            return old_open(file, *args, **kwargs)

        def wrapped_io(file, *args, **kwargs):
            verify_path(file, args, kwargs)
            return old_io(file, *args, **kwargs)

        builtins.open, io.open = wrapped_open, wrapped_io
        try:
            yield
        finally:
            builtins.open, io.open = old_open, old_io

    def verify_modules(self):
        """Учитывать импортированные Python-модули, включая уже загруженные"""
        for name, module in tuple(sys.modules.items()):
            if not name.startswith('research.'):
                continue
            file = getattr(module, '__file__', None)
            if not file or not str(file).endswith('.py'):
                continue
            try:
                path = Path(file).resolve().relative_to(self.root).as_posix()
            except ValueError as error:
                raise ValueError('module_outside_repository:' + name) from error
            if not path.startswith(OWN_DIRECTORY):
                self.verify(path)


def verify_pair(ctx, model, account, account_sha, queue, queue_sha):
    """Проверить связанные состояние счета и отдельную очередь"""
    require(isinstance(account, bytes) and sha(account) == account_sha, 'account_hash_mismatch')
    require(isinstance(queue, bytes) and sha(queue) == queue_sha, 'queue_hash_mismatch')
    doc = json.loads(account)
    require(encode(doc) == account and doc['model'] == model and doc['as_of'] == OPENING
            and doc['complete'] is True, 'account_scope_mismatch')
    q = ctx.window.restore_checkpoint(ctx.bundle.catalog, model, queue, queue_sha)
    require(q['scope'] == 'ARCHIVE' and q['asof'] == OPENING, 'queue_scope_mismatch')
    opened = {(r['security_id'], r['origin']): r for r in q['ledger_state']['rights'] if r['status'] == 'OPEN'}
    account_open = {(r['security_id'], r['origin']): r for r in doc['rights']}
    require(len(opened) == len(account_open) == 6 and opened.keys() == account_open.keys(), 'open_keys_mismatch')
    for key, right in opened.items():
        a = account_open[key]
        require((right['scheduled_date'], Fraction(right['amount_usd'])) == (a['planned'], Fraction(a['amount'])),
                'open_amount_or_plan_mismatch')
    paid = {(r['security_id'], r['origin']) for r in q['ledger_state']['rights'] if r['status'] == 'PAID_CONDITIONAL'}
    require(paid == {tuple(k) for k in doc['paid_rights']}, 'paid_keys_mismatch')
    return doc, q, opened


def isolated_step(root, session, ctx, slot, account_raw, queue, *, hypothetical_sale=False):
    """Изолированное свидетельство отказа, документов реальной торговли нет"""
    model = slot['model']
    account = json.loads(account_raw)
    require(account['complete'] is True and account['model'] == model, 'incomplete_account')
    held = dict(account['positions'])
    universe = ctx.bundle.catalog.universe[slot['signal']]
    positions = {sid: {'quantity': held.get(sid, 0)} for sid in sorted(set(universe) | set(held))}
    previous_qty = held.get(FE, 0)
    if hypothetical_sale:
        positions[FE] = {'quantity': 0}
    pos = encode(dict(model=model, date=NEXT_SESSION, complete=True, scope='ARCHIVE',
                      evidence_ref='R34_TEST_ONLY_NO_EXECUTION', positions=positions))
    phase = encode(dict(model=model, date=NEXT_SESSION, complete=True, scope='ARCHIVE',
                        evidence_ref='R34_TEST_ONLY_NO_EXECUTION'))
    day = encode(dict(slot=slot, date=NEXT_SESSION, previous_date=OPENING, account_sha256=sha(account_raw),
                      queue_sha256=sha(queue), positions_sha256=sha(pos), phase_sha256=sha(phase)))
    before = sha(queue)
    try:
        session.step(root, slot, day, sha(day), queue, pos, phase)
    except session.SessionStop as error:
        require((error.status, error.reason, error.last_closed_date) == ('STOP', 'overdue_open_right', OPENING)
                and error.key.get('security_id') == FE and error.key.get('origin') == FE_ORIGIN
                and error.key.get('scheduled_date') == FE_PLANNED and error.key.get('model') == model,
                'unexpected_session_stop')
        require(sha(queue) == before, 'queue_changed_on_stop')
        return dict(model=model, case='HYPOTHETICAL_FULL_SALE' if hypothetical_sale else 'UNCHANGED',
                    status=error.status, reason=error.reason, last_closed_date=error.last_closed_date,
                    date=NEXT_SESSION, security_id=FE, origin=FE_ORIGIN, planned_date=FE_PLANNED,
                    holding_before=previous_qty, holding_in_test=0 if hypothetical_sale else previous_qty,
                    queue_before_sha256=before, queue_after_sha256=sha(queue), scope='TEST_ONLY_NO_EXECUTION')
    raise ValueError('expected_overdue_stop_not_observed')


def synthetic_sale_check(ctx):
    """Погашение искусственного права при двух последующих позициях"""
    catalog, window, fixtures = ctx.bundle.catalog, ctx.window, ctx.bundle.fixtures
    sid, signal, end = 'TEST.SALE_RIGHT', '2020-02-28', '2020-03-04'
    example = fixtures.synthetic_right(catalog, signal, '2020-03-02', '2020-03-03',
                                       sid, '0.39', end, 175)
    checkpoint = example['checkpoint']
    baseline, rows = None, []
    for quantity in (175, 0):
        pos = fixtures.positions('H', 'SYNTHETIC', {end: {sid: quantity}}, catalog=catalog)
        phase = fixtures.phase('H', 'SYNTHETIC')
        result = window.process_window(catalog, 'H', signal, end, checkpoint, window.sha(checkpoint), pos, phase,
                                       position_pins=fixtures.anchors(pos, [end]),
                                       phase_pins=fixtures.anchors(phase, [end]), synthetic_rows=[])
        require(result['status'] == 'CONDITIONAL' and len(result['events']) == 1, 'synthetic_sale_test_stopped')
        event = result['events'][0]
        require((event['security_id'], event['type'], event['amount_usd']) ==
                (sid, 'dividend_payment', '68.25'), 'synthetic_sale_test_amount_changed')
        actual = result['events'], result['checkpoint']
        require(baseline is None or actual == baseline, 'synthetic_sale_test_invariance_failed')
        baseline = actual
        rows.append(dict(scope='SYNTHETIC_TEST_ONLY', security_id=sid, origin='2020-03-02',
                         planned_date=end, quantity_at_accrual=175, assumed_later_position=quantity,
                         accrued_amount_usd='68.25', conditional_payment_usd=event['amount_usd'],
                         input_queue_sha256=window.sha(checkpoint), output_queue_sha256=window.sha(result['checkpoint']),
                         actual_credit='UNKNOWN', cash_available='UNKNOWN'))
    return rows


def compute(root):
    """Прочитать три исходные пары и проверить сроки без продвижения счета"""
    root = Path(root).resolve()
    require(Path(__file__).resolve().parents[5] == root, 'repository_root_mismatch')
    pins = Pins(root)
    refs = {r['model']: r for r in pins.csv(NEXT)}
    require(set(refs) == {'H', 'B', 'M'} and len(refs) == 3, 'next_models_mismatch')
    for module_path in ('research/hq_reviews/r34/boundary.py', 'research/hq_reviews/r34/ledger.py',
                        'research/hq_reviews/r30/results/terra_b/session.py', *IMPORT_INPUTS):
        pins.verify(module_path)
    saved_path = sys.path[:]
    try:
        sys.path.insert(0, str(root))
        with pins.track():
            boundary = importlib.import_module('research.hq_reviews.r34.boundary')
            session = importlib.import_module('research.hq_reviews.r30.results.terra_b.session')
            _, ctx = session._load(root)
            calendar = ctx.bundle.catalog.calendar
            rows, checks = [], []
            for model in 'HBM':
                slot, handoff, bound = boundary.prepare(model)
                ref = refs[model]
                require((slot['slot'], slot['model'], slot['path'], slot['signal'], slot['authorization']) ==
                        ({'H': '7', 'B': '8', 'M': '9'}[model], model, 'nominal', OPENING, 'NOT_GRANTED'),
                        'slot_mismatch')
                require(bound.inventory == handoff.inventory and bound.inventory_sha256 == ref['inventory_sha256']
                        and sha(bound.inventory) == ref['inventory_sha256']
                        and sha(bound.packet.files['forecast.json']) == ref['forecast_sha256']
                        and sha(bound.packet.lock) == ref['packet_lock_sha256'], 'bound_hash_mismatch')
                account_raw = pins.read(f'research/hq_reviews/r34/inputs/{model}.account.json')
                queue = pins.read(f'research/hq_reviews/r34/inputs/{model}.queue.json')
                account, q, opened = verify_pair(ctx, model, account_raw, ref['account_sha256'],
                                                  queue, ref['queue_sha256'])
                fe = opened.get((FE, FE_ORIGIN))
                require(fe is not None and fe['scheduled_date'] == FE_PLANNED, 'missing_open_fe')
                require(calendar._days.get(FE_PLANNED) == (False, False), 'fe_calendar_mismatch')
                for right in sorted(opened.values(), key=lambda r: (r['scheduled_date'], r['security_id'], r['origin'])):
                    plan = right['scheduled_date']
                    require(plan in calendar._days, 'unknown_planned_calendar_day')
                    trading = calendar._days[plan][0]
                    is_fe = right['security_id'] == FE and right['origin'] == FE_ORIGIN
                    require(is_fe != trading, 'unexpected_individual_plan_status')
                    rows.append(dict(model=model, security_id=right['security_id'],
                                     symbol=dict(right['source_signature'])['source_symbol'], origin=right['origin'],
                                     quantity_before=right['quantity_before'], amount_usd=right['amount_usd'],
                                     planned_date=plan, planned_session='YES' if trading else 'NO',
                                     independent_plan_status='SESSION_IF_REACHED' if trading else 'NONSESSION_STOP',
                                     book_reachability='STOP_2020_03_02', book_stop_reason='overdue_open_right',
                                     conditional_phase='AFTER_TRADE_PHASE_IF_PREREQUISITES_MET' if trading else 'NOT_ON_NONSESSION',
                                     status_at_2020_02_28='OPEN', payment_date='UNKNOWN', actual_credit='UNKNOWN',
                                     cash_available_date='UNKNOWN', cash_available_amount='UNKNOWN',
                                     scope='ARCHIVE_MODEL_CONDITIONAL'))
                for assumed_sale in (False, True):
                    check = isolated_step(root, session, ctx, slot, account_raw, queue,
                                          hypothetical_sale=assumed_sale)
                    check.update(account_sha256=ref['account_sha256'], inventory_sha256=ref['inventory_sha256'],
                                 forecast_sha256=ref['forecast_sha256'], amount_usd=fe['amount_usd'])
                    checks.append(check)
            sale_check = synthetic_sale_check(ctx)
            pins.verify_modules()
    finally:
        sys.path[:] = saved_path
    require(len(rows) == 18 and len(checks) == 6, 'coverage_mismatch')
    return dict(rows=rows, checks=checks, sale_check=sale_check, input_versions=dict(sorted(pins.used.items())))
