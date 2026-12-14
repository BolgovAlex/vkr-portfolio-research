"""Диагностика B8 на двух опубликованных строках. Вход для выбора окна не создается."""

import hashlib
import json
import os
import subprocess
import sys
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REV = "7a6e1c5ded2d37e1f98d1b4fd7dcd1352c9cca23"
PATH = ("research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/"
        "joint_lot_execution/j2/c3/evidence/h2.json")
SHA256 = "48dd9c608cdea263d43284ef379df52f64a1470c805e493213bbe4736078f971"
E = Q(1, 10**9)
A = Q(17, 25)


def read_rows():
    try:
        raw = (ROOT.parent / "public" / "h2.json").read_bytes()
    except FileNotFoundError:
        raw = subprocess.check_output(
            ["git", "show", f"{REV}:{PATH}"], cwd=ROOT,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
        )
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("H2 SHA-256 mismatch")

    # Только для данной хешированной версии. Нумерация с 1. В JSON передаем
    # исключительно H, J внутри score_and_mask_by_rule и поле total_cents.
    lines = raw.splitlines()
    rows = {}
    for role, start in (("F", 114), ("J", 178)):
        if (lines[start - 1].strip() != f'"{role}": {{'.encode()
                or lines[start + 14].strip() != b'"score_and_mask_by_rule": {'):
            raise ValueError("H2 layout mismatch")
        rules = b"\n".join(lines[start + 19:start + 27])
        cents = lines[start + 29]
        rows[role] = json.loads(b"{" + rules + b"," + cents + b"}", parse_float=str)
    return rows


def line(left, right, t):
    return (1 - t) * left + t * right


def value(x):
    with localcontext() as ctx:
        ctx.prec = 25
        return {"exact": str(x), "decimal": str(Decimal(x.numerator) / x.denominator)}


def diagnose(fh, fj, jh, jj, e):
    d0, d1 = fh - jh, fj - jj
    b = d0 - d1
    te, t0 = (d0 - e) / b, d0 / b
    excess = line(fh, fj, A) - line(jh, jj, A) - e
    if not (min(fh, fj, jh, jj) > e and A < te < t0 < 1 and excess > 0
            and line(d0, d1, te) == e and line(d0, d1, t0) == 0):
        raise ArithmeticError("Two-row diagnostic mismatch")
    return {
        "e": str(e), "dH": str(d0), "dJ": str(d1),
        "d_equals_e": value(te), "d_equals_zero": value(t0),
        "d_at_17_over_25_minus_e": value(excess),
        "pair_only_at_d_equals_e": "J",
    }


def counterexamples(fh, fj, jh, jj):
    # У J активна 21. Неупомянутые маски у обеих строк строго выше.
    delta = Q(1, 10**18)
    d0, d1 = fh - jh, fj - jj
    b = d0 - d1
    te = (d0 - E) / b
    tg = (d0 + delta - E) / (b + 2 * delta)
    th = (d0 + delta - E) / b

    def f(t):
        return line(fh, fj, t)

    def j(t):
        return line(jh, jj, t)

    def g(t):
        return f(t) + delta * (1 - 2 * t)

    def h(t):
        return f(t) + delta

    for t in (0, 1):
        for other in (g, h):
            if round(other(t), 16) != round(f(t), 16) or float(other(t)) != float(f(t)):
                raise ArithmeticError("Endpoint summaries differ")
    half = Q(1, 2)
    if not (g(0) > f(0) and g(half) == f(half) and g(1) < f(1)
            and half < tg < te < th < 1
            and min(f(tg), g(tg)) - j(tg) == h(th) - j(th) == E
            and min(f(te), g(te)) - j(te) < E == f(te) - j(te) < h(te) - j(te)):
        raise ArithmeticError("Counterexample mismatch")
    return {
        "delta": str(delta),
        "setup": "Синтетика. f и j проходят через десятичные концы. У J активна маска 21.",
        "same_endpoints_after_rounding": ["16 decimal places", "binary64"],
        "mask_switch": {
            "example": "У F маска 7 равна f, маска 8 равна f+delta*(1-2t). "
                       "При округлении до сравнения и выборе меньшего номера будет 7 на обоих "
                       "концах. Точно при t>1/2 минимум дает 8.",
            "d_equals_e": str(tg),
        },
        "same_mask": {
            "example": "У F активна 7 со значением f+delta на всем отрезке. "
                       "В исходной точке d=e теперь d>e, выбор пары меняется с J на F.",
            "d_equals_e": str(th),
        },
    }


def main():
    rows = read_rows()
    if not (rows["J"]["total_cents"] > rows["F"]["total_cents"]
            and all(rows[r][s]["mask_index"] == m
                    for r, m in (("F", 7), ("J", 21)) for s in ("H", "J"))):
        raise ValueError("Unexpected H2 fields")
    scores = [rows[r][s]["score"] for r in ("F", "J") for s in ("H", "J")]
    dec = [Q(s) for s in scores]
    binary = [Q.from_float(float(s)) for s in scores]
    result = {
        "source": f"{REV}:{PATH}", "sha256": SHA256, "rows": rows,
        "warning": "Диагностика двух строк при допущении аффинности. "
                   "Граница полного списка и точность общих масок не доказаны.",
        "window": "Начать с 0. Для сужения до [17/25,1] нужны полный точный список, "
                  "победитель J при t=1 и проверка D_F(17/25)>D_J(17/25)+e по всем маскам. "
                  "При неизвестной полноте результат UNKNOWN.",
        "d": "D_F - D_J", "decimal": diagnose(*dec, E),
        "binary64_scores": diagnose(*binary, E),
        "binary64_scores_and_e": diagnose(*binary, Q.from_float(1e-9)),
        "synthetic": counterexamples(*dec),
    }
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2)
                             + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
