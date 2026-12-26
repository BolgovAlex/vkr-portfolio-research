"""Авторская сверка по входу R22 из чистой папки, без импорта поиска"""
import json
from pathlib import Path
import sys


def reference():
    sys.path.insert(0, str(Path("code").resolve()))
    from common import FEE, MODES, U, V
    from scenarios import load, problem

    key, ids, positions, nav, matrices, _ = load(Path("input"))
    result = {}
    for interpolation, current in MODES:
        matrix, c, e = problem(ids, positions, nav, matrices[interpolation]["rows"], current)
        capital = 1-FEE*e
        # Денежный остаток плюс стоимость активных долей после сценария
        gross = [capital-sum(c)+sum(x*(1+r) for x,r in zip(c,row,strict=True)) for row in matrix]
        allowed = (0 < capital <= 1 and min(c) >= 0 and max(c) <= U*capital
                   and sum(c) <= V*capital and min(gross) > 0)
        result[interpolation+"/"+current] = dict(gross=list(map(str,gross)), fee=str(FEE*e), valid=allowed)
    return dict(model=key[0], signal=key[1], cases=result)


if __name__ == "__main__":
    print(json.dumps(reference()))
