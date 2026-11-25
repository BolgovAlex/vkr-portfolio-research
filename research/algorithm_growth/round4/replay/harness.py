"""Inject a live sizing policy into the native execution and account verification."""

import ast
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext
from hashlib import sha1
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import ModuleType
from unittest.mock import patch

import pandas as pd

D = Decimal
HERE = Path(__file__).resolve().parent
WORK = HERE.parent
REPOSITORY = HERE.parents[3] if HERE.parent.name == 'round4' else None
SOURCE = {
    'tools/data_foundation/s04_close_replay.py': 'a91f5a97bfd57b3d1dfc0e56c917c10feae85272',
    'tools/data_foundation/s04_joint_2020_r5_verify.py': 'd7fa1969591f5bbc0af6efa8c1d0e53daed018ef',
    'integration/corporate_events_i1.py': 'f56e55613fbd50fee461df5d69011544af644178',
    'tools/s09/conditional_path_2020.py': '373cc81ddbf521866c05792e1a8c8fd8bd08819c',
}
MODES = ('original', 'static_75', 'h43')
METHODS = ('kelly', 'markowitz')


def existing(*paths):
    for path in paths:
        if path is not None and path.exists():
            return path
    raise FileNotFoundError(f'No input among {[str(path) for path in paths if path is not None]}')


def source_path(path, repository=None):
    repository = repository or REPOSITORY
    p = existing(repository / path if repository else None, HERE / 'cache' / path)
    data = p.read_bytes()
    digest = sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()
    if digest != SOURCE[path]:
        raise ValueError(f'Wrong git object for {path}: {digest}')
    return p


def import_file(name, path, repository=None):
    spec = spec_from_file_location(name, source_path(path, repository))
    module = module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def shelf(name, **attributes):
    module = ModuleType(name)
    vars(module).update(attributes)
    return module


def fixture_modules(repository=None):
    """Load exact engine modules, with unreachable dataset-loader dependencies stubbed."""
    corporate = 'integration.corporate_events_i1'
    ledger = import_file(corporate, 'integration/corporate_events_i1.py', repository)
    names = {
        'integration': shelf('integration', corporate_events_i1=ledger),
        corporate: ledger,
        'tools.data_foundation.s04_close_paths': shelf(
            'tools.data_foundation.s04_close_paths', KEY=None, MARKS=None, SESSIONS=None),
        'tools.stage_close.s03': shelf('tools.stage_close.s03', ROOT=HERE, file_info=None,
                                     load_json=None, save_json=None),
    }
    with patch.dict(sys.modules, names):
        engine = import_file('h44_pinned_engine', 'tools/data_foundation/s04_close_replay.py', repository)
    verifier = import_file('h44_pinned_verifier', 'tools/data_foundation/s04_joint_2020_r5_verify.py', repository)
    file = source_path('tools/s09/conditional_path_2020.py', repository)
    tree = ast.parse(file.read_bytes(), filename=str(file))
    orders = ast.Module(
        body=[node for node in tree.body if isinstance(node, ast.FunctionDef)
              and node.name in {'nominal_orders', 'independent_orders'}],
        type_ignores=[],
    )
    assert len(orders.body) == 2
    sizing = {'D': D, 'ROUND_CEILING': ROUND_CEILING, 'ROUND_FLOOR': ROUND_FLOOR}
    exec(compile(orders, str(file), 'exec'), sizing)
    return engine, verifier, ledger, sizing


def risk_router(repository=None):
    route_dir = existing(WORK / 'route', WORK / 'round4_route')
    sys.path.insert(0, str(route_dir))
    from route import RiskRouter
    repository = repository or REPOSITORY
    growth = repository / 'research/algorithm_growth' if repository else None
    h43 = existing(growth / 'round3/routing/run.py' if growth else None, WORK / 'round3_routing/run.py')
    h38 = existing(growth / 'round3/risk/run.py' if growth else None, WORK / 'round3_risk/run.py')
    h32 = existing(growth / 'round2/risk/risk_h32.py' if growth else None, WORK / 'round2/risk/risk_h32.py')
    return RiskRouter(h43=h43, h38=h38, h32=h32)


def day_of(signal):
    return pd.Timestamp(signal.signal_date.iloc[0]).date()


def exact_orders(orders):
    return tuple((issue, D(str(qty)), D(str(limit))) for issue, qty, limit in orders)


def signal_references(signal):
    return {key: D(str(value)) for key, value in
            signal.set_index('security_id').close_nominal_candidate_usd.items()}


def risk_laws(router, windows, ordinal, permitted_ids=None):
    """Cache simulation draws across account modes, with only declared past windows."""
    cached = {}
    permitted_ids = permitted_ids or (lambda names: names)

    def lookup(day):
        if day in cached:
            return cached[day]
        if day not in windows:
            return None
        names, history = windows[day]
        available = set(permitted_ids(names))
        use = [column for column, key in enumerate(names) if key in available]
        if not use:
            return None
        subset = tuple(names[column] for column in use)
        i = ordinal[day]
        cached[day] = router.paths(names=subset, history=history[:, use], design_seed=430001 + 100 * i,
                                   validation_seed=430002 + 100 * i)
        return cached[day]

    return lookup


@contextmanager
def order_policy(engine, verifier, *, method, mode, router, law_by_date):
    """Observe the original packet immediately before native next-close submission."""
    replay, reconcile = engine.replay, verifier.reconcile
    audits = {}
    verified = set()

    def repeated(day, held, prices, nav, cash, fee, raw):
        required = held.keys() | {key for key, _, _ in raw}
        marks = {key: prices[key] for key in sorted(required)}
        orders, audit = router.select(
            signal=day.isoformat(), method=method, mode=mode, held=held, prices=marks,
            nav=nav, cash=cash, fee=fee, orders=raw, law=law_by_date(day),
        )
        return exact_orders(orders), audit, marks

    def wrap_replay(*args, **kwargs):
        original = engine.order_batch

        def order(snapshot, signal, nav, cash, policy, plan, fee, *, round_limits):
            day = day_of(signal)
            assert day not in audits
            held = {key: qty for key, qty in snapshot.positions.items() if qty}
            prices = {**signal_references(signal), **{key: snapshot.marks[key].value for key in held}}
            proposal = original(snapshot, signal, nav, cash, policy, plan, fee, round_limits=round_limits)
            raw = exact_orders(proposal)
            result, audit, marks = repeated(day, held, prices, nav, cash, fee, raw)
            audits[day] = {
                'held': held, 'marks': marks, 'nav': nav, 'settled_cash': cash, 'original_packet': raw,
                'placed_packet': result, 'risk': audit,
            }
            assert mode != 'original' or result == raw
            return proposal if mode == 'original' else result

        with patch.object(engine, 'order_batch', order):
            return replay(*args, **kwargs)

    def wrap_reconcile(*args, **kwargs):
        independent = verifier.recalculate_orders

        def recalculate(case, plan, signal, held, closing, nav, cash, fund_ids, fee):
            day = day_of(signal)
            proposal = independent(case, plan, signal, held, closing, nav, cash, fund_ids, fee)
            raw = exact_orders(proposal)
            prices = {**signal_references(signal), **{key: closing[key] for key in held}}
            record = audits[day]
            assert held == record['held'] and raw == record['original_packet'], (day, method, mode)
            assert abs(nav - record['nav']) < D('1e-22')
            assert abs(cash - record['settled_cash']) < D('1e-22')
            assert {key: prices[key] for key in record['marks']} == record['marks']
            result, _, _ = repeated(day, held, prices, nav, cash, fee, raw)
            assert result == record['placed_packet']
            verified.add(day)
            return proposal if mode == 'original' else result

        with patch.object(verifier, 'recalculate_orders', recalculate):
            return reconcile(*args, **kwargs)

    with patch.object(engine, 'replay', wrap_replay), patch.object(verifier, 'reconcile', wrap_reconcile):
        yield audits
    assert set(audits) == verified


def run_fixed(inputs, settings, method, archived_targets, *, module_set, mode=None, router=None,
              law_by_date=lambda day: None, rights=None, start=None, mutation=None):
    engine, verifier, _, sizing = module_set
    if rights is not None and 'replay_module' not in sizing:
        raise ValueError('Economic rights require the live sizing module patched by RightsTape')
    band = D(settings['limit_band'])
    start = start or date.fromisoformat(settings['first_session'])
    targets = {}
    for day, weights in archived_targets.items():
        key = date.fromisoformat(day) if isinstance(day, str) else day
        targets[key] = {name: D(str(w)) for name, w in weights.items() if D(str(w)) != 0} if weights is not None else None
    markers = {day: signal_references(frame) for day, frame in inputs[2].items()}
    assert markers.keys() <= targets.keys()

    def order(snapshot, signal, nav, cash, policy, plan, fee, *, round_limits):
        day = day_of(signal)
        assert round_limits and policy == method
        held = {key: qty for key, qty in snapshot.positions.items() if qty}
        prices = {**markers[day], **{key: snapshot.marks[key].value for key in held}}
        size = (sizing['replay_module'].nominal_orders if 'replay_module' in sizing else sizing['nominal_orders'])
        return size(targets[day], prices, held, nav, cash, fee, band)

    def recalc(case, plan, signal, held, closing, nav, cash, fund_ids, fee):
        day = day_of(signal)
        prices = {**markers[day], **{key: closing[key] for key in held}}
        size = (sizing['replay_module'].independent_orders if 'replay_module' in sizing else sizing['independent_orders'])
        return size(targets[day], prices, held, nav, cash, fee, band)

    def replay():
        with patch.object(engine, 'order_batch', order):
            trace = engine.replay(settings, inputs, start=start, policy=method,
                                  bps=settings['commission_bps_per_side'], mutation=mutation)
        with patch.object(verifier, 'recalculate_orders', recalc):
            accounting, daily = verifier.reconcile({'name': method}, settings, inputs, trace, {}, mutation=mutation)
        return trace, accounting, daily

    def run():
        if mode is None:
            return replay(), {}
        with order_policy(engine, verifier, method=method, mode=mode, router=router, law_by_date=law_by_date) as audits:
            result = replay()
        return result, audits

    with localcontext() as money:
        money.prec = 40
        if rights is None:
            return run()
        with rights.adapt():
            return run()


def archive_fields(run, cutoff=None):
    trace, _, daily = run
    contains = lambda day: cutoff is None or day <= cutoff
    return {
        'orders_common': [[str(day), [[key, str(q), str(limit)] for key, q, limit in orders]]
                          for day, _, orders in trace[1] if contains(day)],
        'fills_common': [[str(day), key, str(q), str(price), str(fee)]
                         for day, key, q, price, fee in trace[2] if contains(day)],
        'daily_common': [{key: str(value) if isinstance(value, (date, D)) else value
                          for key, value in row.items()} for row in daily if contains(row['date'])],
    }


def archive_parity(run, archival, cutoff=None, last_signal=None):
    actual = archive_fields(run, cutoff)
    for field, rows in actual.items():
        date_in = (lambda r: r['date']) if field == 'daily_common' else (lambda r: r[0])
        end = last_signal if field == 'orders_common' and last_signal is not None else cutoff
        expected = [row for row in archival[field] if end is None or date_in(row) <= str(end)]
        if rows != expected:
            first = next((i for i, (a, b) in enumerate(zip(rows, expected)) if a != b),
                         min(len(rows), len(expected)))
            raise AssertionError((field, first, rows[first:first + 1], expected[first:first + 1]))
    return {field: len(rows) for field, rows in actual.items()}


def matched_summary(runs, common_days=None):
    sessions = [set(row['date'] for row in run[2]) for run in runs.values()]
    common = sorted(set.intersection(*sessions))
    if common_days is not None:
        common = sorted(set(common) & common_days)
    assert common
    funds = {}
    for mode, (trace, ledger, daily) in runs.items():
        rows = [row for row in daily if row['date'] in common]
        funds[mode] = {
            'terminal_nav_usd': str(rows[-1]['nav_usd']),
            'maximum_drawdown': str(max(row['drawdown'] for row in rows)),
            'fills': sum(day in common for day, *_ in trace[2]),
            'fees_usd': str(sum((fee for day, _, _, _, fee in trace[2] if day in common), D(0))),
            'traded_notional_usd': str(sum((abs(qty * mark) for day, _, qty, mark, _ in trace[2]
                                            if day in common), D(0))),
            'stop': trace[0]['unknown'],
            'full_independent_accounting': ledger,
        }
    for mode in MODES:
        terminal = D(funds[mode]['terminal_nav_usd'])
        for baseline in ('original', 'static_75'):
            before = D(funds[baseline]['terminal_nav_usd'])
            funds[mode][f'delta_vs_{baseline}_usd'] = str(terminal - before)
            funds[mode][f'delta_vs_{baseline}_bp'] = str((terminal / before - 1) * 10000)
    return {'first': str(common[0]), 'last': str(common[-1]), 'marks': len(common), 'modes': funds}
