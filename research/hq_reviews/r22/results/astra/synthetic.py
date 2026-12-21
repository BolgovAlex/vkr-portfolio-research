"""Искусственные выпуски и точные границы количества, без рыночных данных"""
from fractions import Fraction as Q
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import MODES, Reject, encode, require
from proof import cell, certify
from search import search


def test():
    examples, cells = [], []
    for count in (8, 10):
        R = [[Q(1 if j < count else -1, 20)+Q((s == j)-(s == j+16), 10)
              for j in range(16)] for s in range(60)]
        c, obj = [Q(0)]*16, {}
        key = ("artificial", count, "separate", "exact")
        search(key, R, c, Q(0), obj)
        proof = certify(key, list(range(16)), R, c, Q(0), obj, "artificial")
        expected = ["cap+" if count == 8 else "buy"]*count+["zero"]*(16-count)
        require(proof["face"] == expected, key, "artificial face")
        examples.append(dict(count=count, face=proof["face"], dimension=proof["dimension"],
                             checks=sum(t["checks"] for t in obj["levels"]), L=proof["lip_upper"]))
    eps = Q(1, 10**28)
    for l, r, result in [(0, 0, 0), (7-eps, 7-eps, 6), (7, 7, 7), (7+eps, 7+eps, 7), (7, 8, None)]:
        records = {m: dict(face="buy", bounds=[Q(l), Q(r)]) for m in MODES}
        try:
            got = cell(("artificial",), 0, Q(1), Q(1), records)[1]
        except Reject as err:
            if err.code != 3:
                raise
            got = None
        require(got == result, ("synthetic",), "integer boundary")
        cells.append([str(l), str(r), got if got is not None else "UNKNOWN"])
    return dict(status="PASS", examples=examples, cells=cells)


if __name__ == "__main__":
    sys.stdout.buffer.write(encode(test()))
