"""Полный перебор малых ступенчатых рядов для сверки формулы средних"""
import sys
from itertools import combinations_with_replacement, product
from fractions import Fraction as F

sys.path.insert(0,sys.argv[1])
from audit_math import two_blocks, flags

n = 0
for qx, qy, d, width, (nx, ny), free in product(range(5), range(5), (-1, 1),
                                               (F(0), F(1, 3)), ((200,200), (150,210), (250,170)), (0,1)):
    N = max(4, qx, qy)
    values = []
    for k in (range(N+1) if free else (N,)):
        for path in combinations_with_replacement({0,width/3,2*width/3,width},k):
            def cost(size):
                return sum(path[:size])+F(3,10000)*sum(100+d*u for u in path[:size])
            values.append(10000*(cost(qy)/ny-cost(qx)/nx))
    low, high = two_blocks(qx,qy,nx,ny,F(300),F(300)+(10000+d*3)*width,free)
    assert (low,high) == (min(values),max(values)), (qx,qy,d,width,nx,ny,free)
    n += 1
assert flags(1,0,1)==dict(strict=0,opposite=0,touch=1,contains_zero=1)
assert flags(-1,-1,1)==dict(strict=0,opposite=1,touch=0,contains_zero=1)
assert flags(0,0,0)==dict(strict=0,opposite=0,touch=1,contains_zero=1)
assert flags(-1,-2,-1)==dict(strict=1,opposite=0,touch=0,contains_zero=0)
print("PASS",n,"synthetic extrema, 4 sign tests")
