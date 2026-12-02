"""Независимая сверка нижних границ VaR и ES при изменении массы режима 1"""
from collections import Counter
from fractions import Fraction as F
import gzip
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import random


HERE = Path(__file__).resolve().parent
BOOKS = HERE.parent
ARMS = ('relative_fixed_blend', 'relative_ml_joint')
LEVELS = (F(19, 20), F(99, 100))


def load_books(scenario, family, variant, unique_paths):
    outcomes_by_arm = []
    for arm in ARMS:
        losses = {}
        for case in scenario['arms'][arm]['cases']:
            regime, access = int(case['regime']), case['access']
            if access == 'separated_1':
                path = BOOKS/'hp_carry_sensitivity/checkpoints'/f'regime_{regime}-{arm}-{variant}.json.gz'
            else:
                path = BOOKS/'annual_forecast_pair/checkpoints_certified'/f'regime_{regime}-{access}-{arm}.json.gz'
            unique_paths.add(path)
            body = path.read_bytes()
            assert sha256(body).hexdigest() == case['checkpoint_sha256']
            book = json.loads(gzip.decompress(body))
            tape = book['ledger']['daily_common']
            assert len(tape) == 253 and tape[-1]['date'] == '2020-12-30' and book['status'] == 'complete'
            assert (int(book['regime']), book['forecast']) == (regime, arm)
            assert book['variant'] == variant if access == 'separated_1' else book['access'] == access
            last = tape[-1]
            nav = sum(F(last[k]) for k in ('settled_cash_usd', 'unsettled_sales_usd',
                                           'dividend_receivables_usd', 'marked_positions_usd'))
            assert nav == F(last['nav_usd']) == F(book['ledger']['nav_on_common_last_mark_usd'])
            loss = 100000-nav
            assert loss == F(case['loss_usd']) == F(book['terminal_loss_usd'])
            assert (regime, access) not in losses
            losses[regime, access] = loss
        assert set(losses) == set(product(range(3), ('published', family+'_0', family+'_1')))
        outcomes_by_arm.append(losses)
    return outcomes_by_arm


def tail_metrics(losses, law, alpha):
    # VaR находим по вероятности строгого превышения, ES - через минимум по порогу убытка
    active = [(losses[key], mass) for key, mass in law.items() if mass > 0]
    assert sum(mass for _, mass in active) == 1
    support = sorted({x for x, _ in active})
    var = min(t for t in support if sum(mass for x, mass in active if x > t) <= alpha)
    es = min(t + sum(mass * max(x-t, 0) for x, mass in active) / alpha for t in support)
    return var, es


def paired_differences(arms, law, alpha):
    a, b = [tail_metrics(x, law, alpha) for x in arms]
    return b[0]-a[0], b[1]-a[1]


def key_of(witness):
    return int(witness['regime']), witness['access']


def split_law(inside, outside, w, rng):
    law = {}
    for group, mass in ((inside,w),(outside,1-w)):
        counts = [rng.randrange(11) for _ in group]
        counts[0] += 1
        for leaf, count in zip(group, counts, strict=True):
            law[leaf] = mass * count/sum(counts)
    return law


def main():
    raw_result = (HERE/'result.json').read_bytes()
    out = json.loads(raw_result)
    protocol = (HERE/'protocol.json').read_bytes()
    assert out['protocol_sha256'] == sha256(protocol).hexdigest()
    for name, digest in json.loads(protocol)['input_sha256'].items():
        assert sha256((BOOKS/name).read_bytes()).hexdigest() == digest
    r28 = json.loads((BOOKS/'forecast_tail_robustness/result.json').read_bytes())['comparisons']
    series = json.loads((BOOKS/'annual_forecast_pair/sensitivity_summary.json').read_bytes())['sensitivity']['series']
    hp = json.loads((BOOKS/'hp_carry_sensitivity/checkpoints/summary.json').read_bytes())['post_hoc']
    scenarios = {'series_R26':(series,'series',None),
                 'separated_price_only':(hp['price_only'],'separated','price_only'),
                 'separated_price_and_dividend':(hp['price_and_dividend'],'separated','price_and_dividend')}
    assert set(scenarios) == set(out['comparisons'])
    files = set()
    counts = Counter()
    rng = random.Random(30144)
    receipt = []
    for name, (scenario, family, variant) in scenarios.items():
        fixed, ml = load_books(scenario, family, variant, files)
        arms = (fixed, ml)
        row = out['comparisons'][name]
        inside, outside = sorted(k for k in fixed if k[0] == 1), sorted(k for k in fixed if k[0] != 1)
        for arm, losses in zip(ARMS, arms, strict=True):
            smallest_high = min(losses[k] for k in inside)
            largest_low = max(losses[k] for k in outside)
            assert smallest_high > largest_low
            published = row['strict_loss_separation'][arm]
            assert (smallest_high, largest_low, smallest_high-largest_low) == tuple(
                F(published[k]) for k in ('minimum_regime_1_loss_usd','maximum_outside_loss_usd','strict_gap_usd'))
        d1, d0 = [min(ml[k] - fixed[k] for k in group) for group in (inside,outside)]
        minima = row['paired_leaf_difference_minima_usd']
        assert d1 == F(minima['regime_1_d1']) == F(r28[name]['difference_bounds_usd'][0])
        assert d0 == F(minima['outside_d0']) and d0 < 0 < d1
        hi, lo = (key_of(row['witnesses'][k]) for k in ('regime_1','outside'))
        assert hi in inside and lo in outside and ml[hi]-fixed[hi] == d1 and ml[lo]-fixed[lo] == d0
        assert set(row['tail_masses']) == set(map(str, LEVELS))
        for level in LEVELS:
            alpha = 1-level
            root = alpha*(-d0)/(d1-d0)
            tail = row['tail_masses'][str(level)]
            assert F(tail['alpha']) == alpha and 0 < root < alpha
            cases = tail['checks']
            assert root == F(cases['strict_positivity']['ES_zero_root_w'])
            assert cases['strict_positivity']['VaR'] == 'w > alpha'
            assert cases['strict_positivity']['ES'] == f'w > {root}'
            assert cases['strict_positivity']['ES_boundary_w_equals_alpha_is_positive'] is True
            assert cases['strict_positivity']['VaR_boundary_w_equals_alpha_is_positive'] is False
            official_masses = set()
            for label, saved in cases.items():
                if 'law' not in saved:
                    continue
                w = F(saved['w'])
                official_masses.add(w)
                law = {}
                for leaf, v in saved['law'].items():
                    r, access = leaf.split('/')
                    law[int(r), access] = F(v)
                assert min(law.values()) >= 0 and sum(law.values()) == 1
                assert sum(v for k,v in law.items() if k[0] == 1) == w
                values = paired_differences(arms, law, alpha)
                assert values == (F(saved['paired_var_difference_usd']), F(saved['paired_es_difference_usd']))
                high_share = min(w,alpha)/alpha
                assert values == (d0 if w <= alpha else d1, d1*high_share + d0*(1-high_share))
                counts['saved_witnesses'] += 1
            epsilon = root / 12345
            samples = official_masses | {F(0),F(1),root-epsilon,root,root+epsilon,alpha-epsilon,alpha,
                                        alpha+epsilon,F(4,9),root/2,(alpha+root)/2}
            for w in sorted(samples):
                lower_var = d0 if w <= alpha else d1
                # При w < alpha хвост состоит из всего старшего блока и части младшего, иначе только из старшего
                inside_share = min(w,alpha)/alpha
                lower_es = d1*inside_share+d0*(1-inside_share)
                assert (lower_var > 0) == (w > alpha)
                assert (lower_es > 0) == (w > root) and (lower_es == 0) == (w == root)
                # Прямые расчеты для всех 18 пар чистых условных веток и для смешанных законов
                minimum_var = minimum_es = None
                for a,b in product(inside,outside):
                    differences = paired_differences(arms, {a:w,b:1-w}, alpha)
                    var, es = differences
                    assert var >= lower_var and es >= lower_es
                    minimum_var = var if minimum_var is None else min(minimum_var,var)
                    minimum_es = es if minimum_es is None else min(minimum_es,es)
                    counts['two_leaf_laws'] += 1
                assert (minimum_var,minimum_es) == (lower_var,lower_es)
                assert paired_differences(arms, {hi:w,lo:1-w}, alpha) == (lower_var,lower_es)
                for _ in range(8):
                    law = split_law(inside, outside, w, rng)
                    var,es = paired_differences(arms,law,alpha)
                    assert var >= lower_var and es >= lower_es
                    counts['mixed_laws'] += 1
                counts['masses_across_panels_and_tails'] += 1
            # В этой проверке 4/9 воспроизводим и при исходных отдельных массах всех трех режимов R28
            restored = {(0,'published'):F(1,9), hi:F(4,9), (2,'published'):F(4,9)}
            assert paired_differences(arms,restored,alpha) == (d1,d1)
            assert paired_differences(arms,{hi:alpha,lo:1-alpha},alpha) == (d0,d1)
            receipt.append(f'{name} alpha={alpha} lower_at_w=alpha VaR={d0} ES={d1} ES_zero={root}')
    assert len(files) == out['verified_unique_books'] == 36
    print('result_sha256',sha256(raw_result).hexdigest())
    print('verified_books',len(files),'panels',len(scenarios),'paired_tail_groups',len(receipt))
    for k in sorted(counts):
        print(k,counts[k])
    for line in receipt:
        print(line)


if __name__ == '__main__':
    main()
