"""Extend the exact H53 native reoptimization bridge through the full H50 tape."""

from argparse import ArgumentParser
from contextlib import ExitStack
from datetime import date
from decimal import Decimal as D, localcontext
import gzip
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

from threadpoolctl import threadpool_limits

import run as h53


HERE = Path(__file__).resolve().parent
WORK = HERE.parent


def load_h50(path):
    sys.path.insert(0, str(path))
    spec = spec_from_file_location('h53_h50_tape', path / 'run.py')
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_refs(args, h50, original_refs, state):
    harness, historical, archive, _, _, settings, modules, standard, joint, fixed, files = original_refs(args)
    resolved = h50.paths(SimpleNamespace(
        repository=args.repository, root=args.root, risk_inputs=args.inputs, market_inputs=args.market_inputs,
        book=args.year_end, settings=None, settlement_dates=args.trade_dates, continuity=args.continuity,
        late_sources=args.late_sources,
    ))
    assert h50.sha(resolved['book']) == historical.ARCHIVE_HASH and h50.sha(resolved['joint']) == historical.JOINT_HASH
    native_rights = h50.late.rights_module(modules, resolved['late_sources']['tools/s09/s04_economic_rights.py'])
    market, rights, audit = h50.market_inputs(resolved, archive, modules, native_rights)
    state['rights'], state['native_rights'] = rights, native_rights
    settings.update(first_session=str(h50.tape.FIRST.date()), last_session=str(h50.tape.LAST.date()),
                    last_signal=str(max(market[2])))
    files.update({k: value for k, value in resolved['continuity'].items()})
    files.update(resolved['late_sources'])
    files.update({'year_protocol': HERE / 'year_protocol.json', 'year_extension': Path(__file__),
                  'h50_tape': Path(h50.tape.__file__), 'h50_rights_bridge': Path(h50.late.__file__),
                  'h50_driver': Path(h50.__file__)})
    return harness, historical, archive, market, audit, settings, modules, standard, joint, fixed, files


def run(args):
    h50 = load_h50(args.h50)
    original_refs, load_native = h53.references, h53.native
    state = {}
    with ExitStack() as stack:
        def pins(*params):
            gate, config, rule, plan = load_native(*params)
            stack.enter_context(patch.object(state['native_rights'], 'gate', gate))
            stack.enter_context(state['rights'].adapt())
            return gate, config, rule, plan

        with patch.object(h53, 'references', lambda flags: make_refs(flags, h50, original_refs, state)):
            with patch.object(h53, 'native', pins):
                outcome = h53.replay(args)
    outcome['id'] = 'M05-H53-native-annual-replay-extension'
    outcome['annual_realized_losses'] = {}
    for method, traces in outcome['outcomes'].items():
        outcome['annual_realized_losses'][method] = {}
        for mode, result in traces['arms'].items():
            days = result['ledger']['daily_common']
            if len(days) > 252:
                assert date.fromisoformat(days[252]['date']) == date(2020, 12, 30) and days[252]['date'] <= outcome['last']
                start, terminal = D(days[0]['nav_usd']), D(days[252]['nav_usd'])
                loss = start - terminal
                outcome['annual_realized_losses'][method][mode] = {
                    'start_date': days[0]['date'], 'terminal_date': days[252]['date'], 'session_intervals': 252,
                    'terminal_loss_usd': str(loss), 'terminal_loss_fraction': str(loss / start),
                    'observed_exceeds_10pct': loss > start * D('0.10'),
                    'observed_exceeds_25pct': loss > start * D('0.25'),
                }
            else:
                outcome['annual_realized_losses'][method][mode] = None
    return outcome


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--h50', type=Path, default=h53.find(WORK / 'year', WORK / 'round5_year'))
    parser.add_argument('--repository', type=Path, default=h53.DEFAULT_CODE_ROOT)
    parser.add_argument('--root', type=Path, default=WORK / 'archive_root')
    parser.add_argument('--inputs', type=Path, default=WORK / 'hyp_risk/inputs')
    for option in ('market-inputs', 'trade-dates', 'year-end', 'continuity', 'late-sources'):
        parser.add_argument('--' + option, type=Path)
    parser.add_argument('--output', type=Path, default=HERE / 'year_result.json.gz')
    parser.add_argument('--summary', type=Path, default=HERE / 'year_summary.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    with threadpool_limits(limits=1), localcontext() as money:
        money.prec = 40
        report = run(args)
    compact = {**report, 'outcomes': {method: {**result, 'arms': {
        mode: {k: v for k, v in case.items() if k not in ('ledger', 'dispatch_audit', 'signals')}
        for mode, case in result['arms'].items()}}
        for method, result in report['outcomes'].items()}}
    for path, data in ((args.output, report), (args.summary, compact)):
        encoded = (json.dumps(data, indent=2, default=str, allow_nan=False) + '\n').encode()
        payload = gzip.compress(encoded, mtime=0) if path.suffix == '.gz' else encoded
        if args.check:
            assert path.read_bytes() == payload, path
        else:
            path.write_bytes(payload)


if __name__ == '__main__':
    main()
