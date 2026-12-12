"""Independent finite-state checks for P37-B. Python 3.11+, no project imports."""
from decimal import Decimal as D, getcontext
from fractions import Fraction as Q
from itertools import product
from math import prod
from statistics import variance

getcontext().prec = 55
W, K = Q(100000), Q('1.0003')
NAMES = 'CDZAB'
LIMIT = 105
EPS = Q('1e-9')


def mean(v):
    return sum(v, Q()) / len(v)


def dec(v):
    return D(v.numerator) / D(v.denominator)


def evaluate(book, paths, masked, force=False):
    """Separate cash reserve from executed cost. Return product of gross growth factors."""
    paid, terminal = [], []
    for path in paths:
        cash, value, gross = W, Q(), Q()
        for name in book:
            x, y = path[name]
            if name == masked or (not force and x > LIMIT):
                continue
            cash -= K*x
            value += y
            gross += x
        assert cash >= 0 and cash + value > 0
        terminal.append(cash+value)
        paid.append(gross)
    return mean(paid), mean(terminal)-W, prod(terminal)/W**len(paths)


def compare(case, a, b, paths, ids, force=False):
    """Rows are money and product ratios. Rank expected logs exactly by products."""
    rows = []
    for mask in [None, *ids]:
        paid_a, gain_a, log_a = evaluate(a, paths, mask, force)
        paid_b, gain_b, log_b = evaluate(b, paths, mask, force)
        rows.append((gain_a-gain_b, log_a/log_b))
        print(case, a, b, mask or '-', str(dec(gain_a-gain_b)),
              f'{dec(log_a/log_b).ln()/len(paths):+.14E}', str(paid_a), str(paid_b))
    return min(d for d, _ in rows), min(ratio for _, ratio in rows)


def small_examples():
    for rev in (0, 1):
        ps = [{'A': (x, y), 'B': (x, 200-y)}
              for x, y in zip([100,110], ([102,98], [98,102])[rev])]
        for name in 'AB':
            assert evaluate(name, ps, None)[0] == 50
            assert evaluate(name, ps, None, True)[1] == Q('-5.0315')
        good, bad = ('A','B') if rev == 0 else ('B','A')
        d, ratio = compare('minimal', good, bad, ps, 'AB')
        assert d == Q('0.985') and ratio == (W+Q('1.97'))/W
        assert evaluate(good, ps, None)[1] == Q('0.985')
        assert evaluate(bad, ps, None)[1] == Q('-1.015')

    xs = [100,110,120]
    rates = [2,-2,0]
    ps = [{name:(x, x*(1+Q(rates[i-j], 100))) for j, name in enumerate('AB')}
          for i,x in enumerate(xs)]
    for name in 'AB':
        assert evaluate(name, ps, None)[0] == Q(100,3)
        assert evaluate(name, ps, None, True)[1] == -Q(299,3000)
    d, ratio = compare('same return marginals', 'A', 'B', ps, 'AB')
    assert d == Q('.01') and ratio == W/(W-Q('.03'))

    ps = [{'A':(100,K*100+t), 'B':(100,K*100-t)} for t in (20,-20)]
    d, ratio = compare('diversification', 'AB', 'AA', ps, 'AB')
    aa, bb = [min(evaluate(b, ps, m)[2] for m in (None,'A','B')) for b in ('AB','AA')]
    assert aa == 1-Q(20, W)**2 and bb == 1-Q(40, W)**2
    assert aa > bb and d == 0 and ratio == aa < 1
    print('min absolute log AB, AA and min paired log',
          *[f'{dec(t).ln()/2:+.14E}' for t in (aa,bb,ratio)])


def large_example():
    # String positions are numerical IDs, independent of alphabetical ticker order.
    possible = [''.join(n for n,bit in zip(NAMES,bits) if bit) for bits in product(range(2),repeat=5)]
    def mark(b):
        return len(b)*100
    def reserve(b):
        return len(b)*K*LIMIT
    def lotkey(b):
        return tuple(int(n in b) for n in NAMES)
    target = Q(3,4)*mark(NAMES)
    # Equal-sized lots and equal remainders: use max nominal, earliest IDs.
    s = max((b for b in possible if mark(b)<=target), key=lambda b:(mark(b),lotkey(b)))
    slack = mark(s)*2//100
    feasible = [b for b in possible if mark(s)-slack<=mark(b)<=mark(s) and reserve(b)<=W
                and all(abs(sum((n in b)-(n in s) for n in g))*100 <= slack for g in ('CD','ZAB'))]
    assert set(feasible)=={'CDZ','CDA','CDB'} and s == 'CDZ' and slack==6
    assert {(mark(b),reserve(b)) for b in feasible} == {(300,Q('315.0945'))}
    m = min(feasible, key=lambda b:(100*len(set(b)^set(s)),lotkey(b)))
    assert m==s
    z = {'Z':(80,98),'A':(102,96),'B':(96,106),'C':(100*K,)*2,'D':(100*K,)*2}
    risk = {b: variance([sum(Q(z[n][i],100)-1 for n in b)/len(b) for i in [0,1]]) for b in feasible}
    print('variance',risk)
    eligible = [b for b in feasible if risk[m]-risk[b] > Q('1e-15')]
    assert set(eligible)=={'CDA','CDB'}
    for first in ((104,106),(106,104)):
        worlds = [{n:(first[i],Q(z[n][i]*first[t],100)) if n in 'ZAB'
                   else (100,100*K) for n in NAMES} for i,t in product(range(2), repeat=2)]
        for force in [False, True]:
            print('first prices',first, 'force',force)
            assert all(evaluate(b,worlds,None,force)[0] == (305 if force else 252) for b in feasible)
            print('net USD', {b:str(dec(evaluate(b,worlds,None,force)[1])) for b in feasible})
            scores = {b:compare('conditional' if not force else 'full', b, m, worlds, NAMES, force)
                      for b in eligible}
            print('min USD + log', {b:(str(dec(a)),f'{dec(g).ln()/len(worlds):+.14E}')
                                    for b,(a,g) in scores.items()})
            target = 'CDB' if force or first[0]==106 else 'CDA'
            assert [b for b,(a,g) in scores.items() if a>EPS]==[target]
            assert [b for b,(a,g) in scores.items() if g>1]==[target]
            expected = ('-1.0815','1.0185') if force else (('1.5344','-1.6156') if first[0]==104
                                                           else ('-1.6156','0.5656'))
            assert [scores[b][0] for b in ('CDA','CDB')] == list(map(Q,expected))
            compare('A vs B', 'CDA', 'CDB', worlds, NAMES, force)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions are required')
    small_examples()
    large_example()
    print('Independent review OK')
