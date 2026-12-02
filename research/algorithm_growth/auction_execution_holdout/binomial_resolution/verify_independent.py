"""Проверка точного биномиального допуска рекурсией по числу исходов"""
from fractions import Fraction as F
from hashlib import sha256
from itertools import product
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
TARGETS = (F(1, 100), F(1, 20))
ALPHAS = (F(1, 20), F(1, 100))


def count_paths(n, p):
    # Целые веса последовательностей с 0, 1, 2 событиями, общий знаменатель b^n
    a, b = p.numerator, p.denominator
    weights = (1, 0, 0)
    denominator = 1
    yield weights, denominator
    for _ in range(n):
        zero, one, two = weights
        weights = ((b-a)*zero, (b-a)*one+a*zero, (b-a)*two+a*one)
        denominator *= b
        yield weights, denominator


def small_cdf(n, p, k):
    # Полный перебор двоичных последовательностей, без формулы биномиальной CDF
    return sum(p ** sum(path) * (1-p) ** (n-sum(path))
               for path in product((0, 1), repeat=n) if sum(path) <= k)


def check_context(protocol, result):
    ctx = result['project_context']
    for name,digest in protocol['input_sha256'].items():
        assert sha256((REPO/name).read_bytes()).hexdigest() == digest == ctx['verified_input_sha256'][name]
    coverage = json.loads((REPO/'research/algorithm_growth/round6/coverage/result.json').read_bytes())
    windows = sorted(coverage['windows'], key=lambda row: row['terminal'])
    assert len(windows) == ctx['m05_monthly_starts'] == 46
    assert sum(w['layers']['continuity_and_cash']['conservative_inventory_support_complete']
               for w in windows) == ctx['m05_full_supported_windows'] == 0
    disjoint = []
    for window in windows:
        if not disjoint or window['origin'] >= disjoint[-1][1]:
            disjoint.append([window['origin'],window['terminal']])
    assert len(disjoint) == ctx['m05_max_non_overlapping_return_windows'] == 4
    assert disjoint == ctx['m05_non_overlapping_windows']
    overlap = coverage['session_overlap']
    assert (overlap['unique_return_sessions'],overlap['overlapping_return_sessions']) == (1197,1156)
    annual = json.loads((REPO/'research/algorithm_growth/auction_execution_holdout/protocol.json').read_bytes())
    assert (annual['origin'],annual['terminal'],annual['sessions']) == ('2025-12-31','2027-01-04',252)
    assert ctx['reserved_year']['origin'] == annual['origin'] and ctx['reserved_year']['terminal'] == annual['terminal']
    assert ctx['reserved_year']['sessions_required'] == annual['sessions']
    assert result['assumptions']['conditional_scenario_results_are_empirical_frequency_evidence'] is False
    return disjoint


def verify_minima(result):
    rows = result['sample_size_thresholds']
    receipt = {}
    checks = 0
    for p in TARGETS:
        bounds = {}
        for alpha,k in product(ALPHAS,range(3)):
            bounds[alpha,k] = rows[str(p)][str(alpha)][str(k)]
        last = max(entry['n'] for entry in bounds.values())
        previous = {}
        for n,(weights,den) in enumerate(count_paths(last,p)):
            for (alpha,k), row in bounds.items():
                if n > row['n']:
                    continue
                numerator = sum(weights[:k+1])
                passes = numerator * alpha.denominator <= den * alpha.numerator
                if n == row['n']:
                    assert passes and previous[alpha,k] > alpha
                    assert F(numerator,den) == F(row['cdf_at_n_exact'])
                    assert previous[alpha,k] == F(row['cdf_at_n_minus_1_exact'])
                    assert row['n_passes'] is True and row['n_minus_1_fails'] is True
                else:
                    assert not passes
                previous[alpha,k] = F(numerator,den)
                checks += 1
        for alpha in ALPHAS:
            receipt[p,alpha] = [bounds[alpha,k]['n'] for k in range(3)]
    return receipt,checks


def verify_small_samples(result):
    rows = result['worst_case_unknown_outcomes']
    zero = result['zero_event_one_sided_upper_limits']
    limits_count = completion_count = 0
    rounding_unit = F(1,10**30)
    for n,alpha in product((1,3,4), ALPHAS):
        limits = {}
        for k in range(min(n,2)+1):
            entry = rows[str(n)][str(alpha)][str(k)]
            value = F(entry['probability'])
            if k == n:
                assert value == 1
            else:
                lo,hi = value-rounding_unit/2,value+rounding_unit/2
                assert small_cdf(n,lo,k) >= alpha >= small_cdf(n,hi,k)
            percent = F(entry['percent_2dp'].rstrip('%'))
            assert abs(percent-100*value) <= F(1,200)
            if k == 0:
                assert entry == zero[str(n)][str(alpha)]
                if n == 1:
                    assert value == 1-alpha
            limits[k] = value
            limits_count += 1
        # Каждый способ скрыть хоть один результат: полный счет не превышает
        # количества подтвержденных событий плюс числа скрытых исходов
        for truth in product((0,1), repeat=n):
            for mask in product((False,True), repeat=n):
                known_events = sum(x for x,hidden in zip(truth,mask,strict=True) if not hidden)
                worst = known_events+sum(mask)
                if worst in limits:
                    assert sum(truth) <= worst and limits[sum(truth)] <= limits[worst]
                    completion_count += 1
    return limits_count, completion_count


def main():
    raw = (HERE/'result.json').read_bytes()
    result = json.loads(raw)
    protocol = (HERE/'protocol.json').read_bytes()
    assert sha256(protocol).hexdigest() == result['protocol_sha256']
    check_context(json.loads(protocol), result)
    sample_sizes, count = verify_minima(result)
    limits, completions = verify_small_samples(result)
    for alpha in ALPHAS:
        dependent = result['arbitrary_dependence_counterexample'][str(alpha)]
        upper = F(dependent['one_sided_upper_limit_after_zero_events'])
        # Если все индикаторы равны одной случайной величине, нулевой счет имеет массу 1-p
        assert upper == 1-alpha and dependent['zero_event_probability_for_any_n'] == '1-p'
    print('result_sha256',sha256(raw).hexdigest())
    print('sample_size_problems',len(sample_sizes)*3,'exact_acceptance_inequalities',count)
    for (p,alpha),nums in sample_sizes.items():
        print('target',p,'confidence',1-alpha,'n_for_0_1_2',*nums)
    print('small_sample_upper_limits_checked',limits,'classification_and_missingness_patterns',completions)
    print('development_windows',46,'fully_supported',0,'maximum_disjoint',4,'shared_return_sessions',1156,'unique_return_sessions',1197)


if __name__ == '__main__':
    main()
