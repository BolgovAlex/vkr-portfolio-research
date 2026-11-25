"""Test frozen and reselected whole-lot dispatch on alternative terminal scenario laws."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits


HERE = Path(__file__).resolve().parent
WORK = HERE.parent
PROTOCOL = HERE / 'protocol.json'
H43 = WORK / 'round3_routing/run.py'
H38 = WORK / 'round3_risk/run.py'
H32 = WORK / 'round2/risk/risk_h32.py'
PRIOR = WORK / 'round3_routing/result.json'


def load(path, name):
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def blocks(history, width):
    assert history.shape[0] == 253 and np.isfinite(history).all() and (history > 0).all()
    assert 252 % width == 0
    gross = history[width:] / history[:-width]
    mean = gross.mean(axis=0)
    target = (mean + mean.mean()) / 2
    return np.log(gross * (target / mean))


def simulate(block_log, seed, count, width):
    rng = np.random.default_rng(seed)
    draws = rng.integers(len(block_log), size=(count, 252 // width))
    returns = np.concatenate([np.expm1(block_log[part].sum(axis=1)) for part in np.array_split(draws, 16)])
    return returns, sha256(draws.astype('<i8', copy=False).tobytes()).hexdigest()


def laws_for_split(state, laws, randomization, split):
    returns, receipts, raw = {}, {}, {}
    for law in laws:
        group, width = law['seed_group'], law['block_sessions']
        seed = (randomization[f'{split}_seed_base'] + state['rank'] * randomization['signal_stride']
                + group * randomization['law_stride'])
        if group not in raw:
            raw[group] = simulate(state['blocks'][width], seed, randomization['paths_per_split'], width)
        result, digest = raw[group]
        receipts[law['id']] = {'seed': seed, 'indices_sha256': digest}
        stress = law['negative_terminal_amplification']
        if stress == 1.:
            returns[law['id']] = result
        else:
            stressed = np.maximum(-1., np.where(result < 0., stress * result, result))
            assert (stressed <= result).all()
            returns[law['id']] = stressed
    return returns, receipts


def score(curves, fraction, h43, h32):
    base, marginals = curves
    return h43.stat(h32, h43.envelope(base, marginals, fraction))


def dates_and_packets(root, inputs, laws, original, ratios, h43, h38, h32):
    archive, methods, dates, eligible, all_days, prices = h32.read_data(root, inputs)
    wide = prices.pivot(index='date', columns='ticker', values='adj_close')
    source = prices.pivot(index='date', columns='ticker', values='source')
    prior = {(row['signal'], row['method']): row for row in original['packets']}
    states, rows = [], []
    for rank, stamp in enumerate(dates):
        day = pd.Timestamp(stamp)
        history_dates = all_days[all_days <= day][-253:]
        pool = eligible.loc[eligible.signal_date.eq(day) & eligible.first_session.le(history_dates[0])]
        pool = pool.sort_values('security_id')
        prices = wide.reindex(index=history_dates, columns=pool.provider_ticker)
        valid = prices.notna().all() & source.reindex(index=history_dates, columns=prices.columns).nunique().eq(1)
        pool = pool.loc[pool.provider_ticker.isin(prices.columns[valid])]
        assert len(pool) == archive['roster_by_signal'][stamp]
        names = pool.security_id.tolist()
        marks = dict(zip(names, pool.close_nominal_candidate_usd, strict=True))
        history = prices.loc[:, pool.provider_ticker].to_numpy()
        ready = []
        for method in h32.METHODS:
            previous = prior[stamp, method]
            packet, status = h38.wire_orders(methods[method], stamp, names, marks)
            assert previous['status'] == status
            receipt = {'signal': stamp, 'method': method, 'status': status}
            rows.append(receipt)
            if packet is None:
                receipt['missing_issue_keys'] = previous.get('missing_issue_keys', [])
                continue
            dispatches, amount = h43.fixed_dispatches(packet, ratios, h38)
            for ratio in ratios:
                assert dispatches[ratio][1]['orders_whole_lots'] == previous['design']['grid'][ratio]['orders_whole_lots']
                assert dispatches[ratio][1]['buy_reservation_at_limits_usd'] == previous['design']['grid'][ratio]['buy_reservation_at_limits_usd']
            receipt['original_buy_reservation_usd'] = str(amount)
            receipt['buy_dispatch_by_grid'] = {name: {key: value for key, value in r.items() if key != 'orders_whole_lots'}
                                               for name, (_, r) in dispatches.items()}
            receipt['h43_frozen'] = {
                'ratio': previous['design']['selected_ratio'],
                'was_positive_rescue': previous['validation']['positive_presized_validation_rescue'],
            }
            ready.append((packet, dispatches, receipt))

        widths = {law['block_sessions'] for law in laws}
        state = {'rank': rank, 'signal': stamp, 'blocks': {width: blocks(history, width) for width in widths},
                 'packets': ready}
        np.testing.assert_allclose(state['blocks'][21], h43.log_law(history), rtol=0., atol=2e-14)
        states.append(state)
    return states, rows


def select(state, laws, randomization, ratios, h43, h32):
    returns, receipts = laws_for_split(state, laws, randomization, 'design')
    for packet, mapping, row in state['packets']:
        scores, choices = {}, {}
        for law, scenarios in returns.items():
            curves = h43.payoff_terms(packet, scenarios)
            scores[law] = {ratio: score(curves, mapping[ratio][0], h43, h32) for ratio in ratios}
            eligible = [ratio for ratio in ratios if scores[law][ratio]['passes']]
            choices[law] = eligible[-1] if eligible else None
        passing_all = [ratio for ratio in ratios if all(q[ratio]['passes'] for q in scores.values())]
        row['design'] = {'by_law': scores, 'selected_by_law': choices,
                         'joint_choice': passing_all[-1] if passing_all else None}
    return receipts


def validate(state, laws, randomization, h43, h32):
    returns, receipts = laws_for_split(state, laws, randomization, 'validation')
    for packet, mapping, row in state['packets']:
        results = {}
        for law, scenarios in returns.items():
            curves = h43.payoff_terms(packet, scenarios)
            variants = {
                'original': '1.00', 'cancel_buys': '0.00', 'static_75': '0.75',
                'frozen_h43': row['h43_frozen']['ratio'], 'reselected': row['design']['selected_by_law'][law],
                'joint_design': row['design']['joint_choice'],
            }
            by_arm = {}
            for arm, ratio in variants.items():
                if ratio is None:
                    by_arm[arm] = None
                    continue
                fraction, dispatch = mapping[ratio]
                by_arm[arm] = {'ratio': ratio, 'stats': score(curves, fraction, h43, h32),
                               'positive_buys': dispatch['buy_shares'] > 0}
            held = h43.stat(h32, curves[0])
            for arm in by_arm.values():
                if arm is not None:
                    arm['positive_rescue'] = (arm['positive_buys'] and arm['stats']['passes'] and
                                              not by_arm['original']['stats']['passes'])
            zero, full = by_arm['cancel_buys']['stats'], by_arm['original']['stats']
            assert not full['passes'] or zero['passes']
            assert not zero['passes'] or held['passes']
            results[law] = {'held_only': held, 'arms': by_arm}
        # The stressed marginal law is identical pathwise on the positive side and
        # strictly worsens some negative returns. All admissible positions are long-only.
        centered = h43.payoff_terms(packet, returns['centered_21'])
        stressed = h43.payoff_terms(packet, returns['downside_21'])
        for fraction, _ in mapping.values():
            optimistic = h43.envelope(*centered, fraction)
            adverse = h43.envelope(*stressed, fraction)
            assert np.max(optimistic - adverse) < 3e-12
        row['validation'] = results
    return receipts


def passing(arm):
    return arm is not None and arm['stats']['passes']


def summarize(rows, laws):
    scored = [row for row in rows if row['status'] == 'scored']
    alternatives = [law['id'] for law in laws if law['id'] != 'centered_21']
    modes = ('original', 'cancel_buys', 'static_75', 'frozen_h43', 'reselected', 'joint_design')
    groups = {}
    for law in (q['id'] for q in laws):
        layer = {'scored': len(scored)}
        checks = [(row, row['validation'][law]['arms']) for row in scored]
        layer['pass'] = {mode: sum(passing(arms[mode]) for _, arms in checks) for mode in modes}
        layer['certified_positive_buys'] = {
            mode: sum(passing(arms[mode]) and arms[mode]['positive_buys'] for _, arms in checks)
            for mode in modes
        }
        layer['positive_rescues'] = {mode: sum(arms[mode] is not None and arms[mode]['positive_rescue']
                                             for _, arms in checks) for mode in modes}
        layer['reselected_design_false_passes'] = [
            {'signal': row['signal'], 'method': row['method'], 'ratio': arms['reselected']['ratio']}
            for row, arms in checks if arms['reselected'] is not None and not passing(arms['reselected'])]
        layer['frozen_h43_previous_certificate_fails'] = [
            {'signal': row['signal'], 'method': row['method'], 'ratio': arms['frozen_h43']['ratio']}
            for row, arms in checks if arms['frozen_h43'] is not None and not passing(arms['frozen_h43'])]
        layer['reselected_sizes'] = dict(Counter(str(row['design']['selected_by_law'][law]) for row, _ in checks))
        layer['held_only_fails'] = sum(not row['validation'][law]['held_only']['passes'] for row in scored)
        layer['held_passes_sells_cancel_only_fails'] = sum(
            row['validation'][law]['held_only']['passes'] and not passing(arms['cancel_buys'])
            for row, arms in checks)
        groups[law] = layer

    tracked = []
    for row in scored:
        if not row['h43_frozen']['was_positive_rescue']:
            continue
        by_law = {law: measures['arms']['frozen_h43'] for law, measures in row['validation'].items()}
        tracked.append({'signal': row['signal'], 'method': row['method'], 'frozen_ratio': row['h43_frozen']['ratio'],
                        'passed_laws': [name for name, arm in by_law.items() if passing(arm)],
                        'rescued_laws': [name for name, arm in by_law.items() if arm['positive_rescue']],
                        'passes_every_alternative': all(passing(by_law[law]) for law in alternatives),
                        'rescues_every_alternative': all(by_law[law]['positive_rescue'] for law in alternatives)})
    joint = [row for row in scored if row['design']['joint_choice'] is not None]
    complete_joint = [row for row in joint if all(passing(m['arms']['joint_design']) for m in row['validation'].values())]
    joint_positive = [row for row in complete_joint if all(m['arms']['joint_design']['positive_buys'] for m in row['validation'].values())]
    joint_rescues = [row for row in joint_positive if all(row['validation'][law]['arms']['joint_design']['positive_rescue']
                                                        for law in alternatives)]
    return {
        'by_law': groups, 'tracked_h43_six': tracked,
        'h43_positive_rescues_passing_all_alternatives': sum(q['passes_every_alternative'] for q in tracked),
        'h43_positive_rescues_rescuing_all_alternatives': sum(q['rescues_every_alternative'] for q in tracked),
        'joint_design': {'designs': len(joint), 'pass_all_laws': len(complete_joint), 'positive_pass_all_laws': len(joint_positive),
                         'positive_rescue_every_alternative_law': len(joint_rescues),
                         'false_pass_packet_laws': [{'signal': row['signal'], 'method': row['method'],
                                                     'ratio': row['design']['joint_choice'],
                                                     'failed_laws': [law for law, case in row['validation'].items()
                                                                     if not passing(case['arms']['joint_design'])]}
                                                    for row in joint if row not in complete_joint]},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=WORK / 'archive_root')
    parser.add_argument('--inputs', type=Path, default=WORK / 'hyp_risk/inputs')
    parser.add_argument('--h43', type=Path, default=H43.parent)
    parser.add_argument('--h38', type=Path, default=H38)
    parser.add_argument('--h32', type=Path, default=H32)
    parser.add_argument('--output', type=Path, default=HERE / 'result.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()

    h43_runner, previous = args.h43 / 'run.py', args.h43 / 'result.json'
    h43, h38, h32 = load(h43_runner, 'h43_routers'), load(args.h38, 'h38_routers'), load(args.h32, 'h32_law')
    plan = json.loads(PROTOCOL.read_text())
    old = json.loads(previous.read_text())
    laws, pairs, grid = plan['laws'], plan['randomization'], plan['grid']
    assert pairs['paths_per_split'] == 2048
    inputs_sha256 = {
        name: h43.digest(h32.resolve(args.root, args.inputs, name)) for name in h32.SRC if name != 'h25'
    }
    assert inputs_sha256 == old['provenance']['input_sha256'], 'H43 source identity differs'
    with threadpool_limits(limits=1):
        states, rows = dates_and_packets(args.root, args.inputs, laws, old, grid, h43, h38, h32)
        assert len(rows) == 24 and sum(row['status'] == 'scored' for row in rows) == 23
        design = {state['signal']: select(state, laws, pairs, grid, h43, h32) for state in states}
        # The hash is issued before running any validation draws. It can be
        # reconstructed from the result without looking at validation outcomes.
        frozen = [{name: row[name] for name in ('signal', 'method', 'h43_frozen', 'design')}
                  for row in rows if row['status'] == 'scored']
        receipt = sha256(json.dumps(frozen, sort_keys=True, allow_nan=False).encode()).hexdigest()
        validation = {state['signal']: validate(state, laws, pairs, h43, h32) for state in states}
    for day, seeds in design.items():
        assert all(seeds[law]['seed'] != validation[day][law]['seed'] and
                   seeds[law]['indices_sha256'] != validation[day][law]['indices_sha256'] for law in seeds)
        assert seeds['centered_21'] == seeds['downside_21']
        assert validation[day]['centered_21'] == validation[day]['downside_21']
    seeds = {q['seed'] for era in (design, validation) for date in era.values() for q in date.values()}
    old_seeds = {q[name] for q in old['seed_records'] for name in ('design_seed', 'validation_seed')}
    assert len(seeds) == 72 and seeds.isdisjoint(old_seeds)

    report = {'study': 'H45', 'laws': laws, 'summary': summarize(rows, laws), 'design_freeze_sha256': receipt,
              'design_seeds_by_signal': design, 'validation_seeds_by_signal': validation, 'packets': rows,
              'provenance': {label: h43.digest(path) for label, path in (
                  ('protocol.json', PROTOCOL), ('run.py', Path(__file__)),
                  ('round3_routing/run.py', h43_runner), ('round3_risk/run.py', args.h38),
                  ('risk_h32.py', args.h32), ('result.json', previous),
              )},
              'original_source_sha256': inputs_sha256}
    payload = json.dumps(report, indent=2, allow_nan=False) + '\n'
    if args.check:
        assert args.output.read_text() == payload
    else:
        args.output.write_text(payload)
    print(json.dumps(report['summary'], indent=2))


if __name__ == '__main__':
    main()
