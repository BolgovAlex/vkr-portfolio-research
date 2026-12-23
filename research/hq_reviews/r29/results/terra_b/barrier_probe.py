"""Одна изолированная проверка прежнего приемника штаба, без годового пути"""

import importlib
import importlib.abc
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace


BASE = 'research/hq_reviews/'
FILES = (
    'r22/packets.py', 'r26/results/astra/intake.py', 'r26/results/sol_1/checks.py',
    'r26/results/sol_1/decision.py', 'r26/results/sol_2/month_ledger.py',
    'r27/results/sol_1/adapter.py', 'r27/results/sol_2/inputs.py', 'r27/results/sol_2/window.py',
    'r27/results/terra_a/bridge.py', 'r28/connect.py', 'r28/results/astra/kelly.py',
    'r28/results/sol_1/binding.py', 'r28/results/sol_2/assembly.py', 'r28/results/terra_a/quote.py',
    'r28/results/terra_b/r28_terra_b.py', 'r28/results/terra_b/run.py',
    'r27/results/astra/kelly.py', 'r27/results/astra/sources.py', 'r29/barriers.py', 'r29/transfer.py',
)
EXTRA = {
    'r27/results/astra/kelly.py': '5b652525b0c0e42389b9528dabed9a58df4f0be36a90b805837d5189ab62c81e',
    'r27/results/astra/sources.py': '962f8e47eca2eb8f2e34ca6dc104acf9ac3355e8d840dedc590df83e574d7320',
    'r29/barriers.py': '04622da7b388780f9b5f9ab58152d57cbc5e061633aee0dda7324fa8e641c8ed',
    'r29/transfer.py': '945ab3f6cb3a246b92239eb7eb001cad1a5caecbaca24314893d00dd2a16580d',
}
VRSK = 'CUSIP.92345Y106'


class _Loader(importlib.abc.Loader):
    def __init__(self, path, source, root):
        self.path, self.source, self.root = path, source, root

    def exec_module(self, module):
        module.__file__ = str(self.root / self.path)
        exec(compile(self.source, self.path, 'exec'), module.__dict__)


class _Finder(importlib.abc.MetaPathFinder):
    def __init__(self, ctx, sources):
        self.ctx, self.sources = ctx, sources

    def find_spec(self, fullname, path=None, target=None):
        if fullname in self.sources:
            name, payload = self.sources[fullname]
            return importlib.util.spec_from_loader(fullname, _Loader(name, payload, self.ctx.root))
        if fullname.startswith('research.'):
            relative = Path(*fullname.split('.'))
            if (self.ctx.root / relative.with_suffix('.py')).is_file() or (self.ctx.root / relative / '__init__.py').is_file():
                raise ImportError('unlisted_project_import: ' + fullname)
        return None


def probe(ctx, args, resolved):
    """Вызвать только receive на 12.06 и сохранить исходные остановки"""
    for path, digest in EXTRA.items():
        ctx._pin(BASE + path, digest)
    sources = {}
    for path in FILES:
        full = BASE + path
        name = path.removesuffix('.py').replace('/', '.')
        if path.startswith('r29/'):
            name = Path(path).stem
        else:
            name = 'research.hq_reviews.' + name
        sources[name] = (full, ctx.read(full))
    collisions = set(sources) & set(sys.modules)
    if collisions:
        raise ValueError('barrier_module_already_loaded')
    prior_modules, prior_path, prior_finders = set(sys.modules), sys.path[:], sys.meta_path[:]
    try:
        sys.path.insert(0, str(ctx.root))
        sys.meta_path.insert(0, _Finder(ctx, sources))
        barriers = importlib.import_module('barriers')
        signal, day, previous = '2020-05-29', '2020-06-12', '2020-06-11'
        if (args['slot']['model'], args['slot']['signal'], args['slot']['path']) != ('H', signal, 'nominal'):
            raise ValueError('unexpected_barrier_example_slot')
        source = [r for r in ctx.bundle.catalog.source_rows(signal, day) if r['security_id'] == VRSK]
        if len(source) != 1 or source[0]['usability'] != 'CONDITIONAL':
            raise ValueError('ordinary_event_source_missing')
        events = [r for r in args['result']['events'] if r['security_id'] == VRSK]
        terms = [r for r in args['result']['event_terms'] if r['security_id'] == VRSK]
        if (len(events) != 1 or len(terms) != 1 or events[0]['amount_usd'] != '0.81'
                or terms[0]['per_share'] != source[0]['cash_per_share_usd']
                or terms[0]['planned'] != source[0]['scheduled_date']):
            raise ValueError('ordinary_event_example_mismatch')
        anchor = {('H', VRSK, day): (source[0]['scheduled_date'], barriers.ledger.money(source[0]['cash_per_share_usd']))}
        window = SimpleNamespace(model='H', signal=signal,
                                 key=dict(model='H', signal=signal, execution=args['slot']['execution']))
        records = dict(args['result'], conditions=resolved)
        notes = barriers.receive(window, records, previous, anchor)
        expected = {(signal, day, 'CUSIP.233331107'), (signal, day, 'CUSIP.58933Y105')}
        if (set(notes) != expected or any(n['status'] != 'STOP' or n['reason'] != 'invalid_event_condition'
                                         or n['source_status'] != 'STOP' for n in notes.values())):
            raise ValueError('unexpected_r28_consumer_response')
        return dict(scope='R28_CONSUMER_FORM_ONLY', outcome='STOP', reason='invalid_event_condition',
                    source_status='STOP', resolved_action_status='CONDITIONAL', blocked_keys=len(notes),
                    ordinary_event='VRSK', ordinary_amount_usd='0.81', ordinary_plan='2020-06-30',
                    actual_cash='UNKNOWN', note='R29 Sol 2 должен отдельно проверить условие')
    finally:
        sys.path[:] = prior_path
        sys.meta_path[:] = prior_finders
        for name in set(sys.modules) - prior_modules:
            if name in sources or name == 'research' or name.startswith('research.'):
                sys.modules.pop(name, None)
