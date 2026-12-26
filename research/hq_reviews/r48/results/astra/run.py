"""R48 Astra. Сводки, точные векторы и восстановление одной строки"""

import csv
import hashlib
import json
import sys
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from geometry import mix
from sizing import PAIRS, PAYOUTS, SCOPE, UNIT, check, load_pins
from value import at, continuous, value_books


def rat(n):
    return f"{n.numerator}/{n.denominator}"


def usd(n):
    """Точное количество USD, для нецелого числа миллионных - дробь в USD"""
    n = F(n)
    if n.denominator != 1:
        return rat(n / UNIT)
    q, r = divmod(abs(n.numerator), UNIT)
    return f"{'-' if n < 0 else ''}{q}.{r:06d}"


def mask_vector(mask):
    check(0 <= mask < 2**14, "mask")
    return tuple(F((mask >> j) & 1) for j in range(14))


def directions(hit, point, shared):
    z = hit.patch.coefficients(point)
    if shared:
        return z, z
    return (z[0],) * 14, (z[1],) * 14


def threshold_vectors(hit, a, b, goal):
    """Если возможно, даем простой пример с одинаковой надбавкой на части выпусков"""
    t = hit.value
    sign = 1 if a.base > b.base else -1
    if (goal == "EQUAL") == hit.attained and t < 1:
        above = F((t * 10**9) // 1 + 1, 10**9)
        for neutral in (False, True):
            bits = [sign * (x - y) > 0 or (neutral and x == y > 0)
                    for x, y in zip(a.plan.weights, b.plan.weights, strict=True)]
            z, w = [tuple(u if on else F(0) for on in bits) for u in (t, above)]
            _, i, v = at(a, z)
            _, j, u = at(b, z)
            _, k, r = at(a, w)
            _, l, s = at(b, w)
            if (i, j) == (k, l) == (hit.i, hit.j) and v == u and sign * (r - s) < 0:
                return z, w
    return (hit.patch.coefficients(hit.point),
            hit.patch.coefficients(mix(hit.point, hit.toward, F(1, 10**9))))


def analyze(books):
    ranges, shocks, witnesses = [], [], []
    vectors = {}

    def label(z):
        return vectors.setdefault(z, f"V{len(vectors)+1:03d}")

    for pair in PAIRS:
        for payout in PAYOUTS:
            key = dict(pair=pair, payout=payout)
            a, b = [books[m, payout] for m in pair.split("-")]
            shared, cells = continuous(a, b)
            independent, _ = continuous(a, b, False)
            diff = [u - v for u, v in zip(a.corners, b.corners, strict=True)]
            initial = diff[0]
            check(initial != 0, "initial tie")
            lo, hi = shared["INF"], shared["SUP"]
            il, ih = independent["INF"], independent["SUP"]
            check(il.value <= lo.value <= min(diff) <= max(diff) <= hi.value <= ih.value, key)
            ranges.append(dict(
                **key, inf_usd=usd(lo.value), sup_usd=usd(hi.value),
                inf_attained=int(lo.attained), sup_attained=int(hi.attained),
                corner_min_usd=usd(min(diff)), corner_max_usd=usd(max(diff)),
                independent_inf_usd=usd(il.value), independent_sup_usd=usd(ih.value),
                independent_inf_attained=int(il.attained), independent_sup_attained=int(ih.attained),
                corner_negative=sum(v < 0 for v in diff), corner_zero=diff.count(0),
                corner_positive=sum(v > 0 for v in diff), nonempty_pieces=cells))

            def record(case, stage, za, zb, offsets, mask=""):
                x, i, actual_a = at(a, za)
                y, j, actual_b = at(b, zb)
                c, d = offsets if offsets else (i, j)
                u, v = a.offsets[c] - x, b.offsets[d] - y
                t = max(*za, *zb)
                if stage != "LIMIT":
                    check((i, j) == (c, d), (key, case, stage))
                witnesses.append(dict(
                    **key, case=case, stage=stage, left_vector=label(za), right_vector=label(zb),
                    mask=mask, t=rat(t), left_cell=c, right_cell=d,
                    left_nav_usd=usd(u), right_nav_usd=usd(v), difference_usd=usd(u-v),
                    left_at_usd=usd(actual_a), right_at_usd=usd(actual_b)))
                return t, u-v

            for name, pick in (("CORNER_MIN", min), ("CORNER_MAX", max)):
                mask = diff.index(pick(diff))
                z = mask_vector(mask)
                _, delta = record(name, "EXACT", z, z, None, str(mask))
                check(delta == diff[mask], name)

            for pool, common in ((shared, True), (independent, False)):
                for side in ("INF", "SUP"):
                    hit = pool[side]
                    name = ("SHARED_" if common else "INDEPENDENT_") + side
                    stages = [("EXACT", hit.point)] if hit.attained else [
                        ("LIMIT", hit.point), ("INTERIOR", hit.toward)]
                    for stage, point in stages:
                        za, zb = directions(hit, point, common)
                        _, delta = record(name, stage, za, zb, (hit.i, hit.j))
                        if stage != "INTERIOR":
                            check(delta == hit.value, name)

            for goal in ("EQUAL", "REVERSE"):
                if goal not in shared:
                    shocks.append(dict(**key, goal=goal, initial_usd=usd(initial),
                                       inf_t="", attained=0, feasible_t="", status="IMPOSSIBLE"))
                    continue
                hit = shared[goal]
                z, w = threshold_vectors(hit, a, b, goal)
                lower, delta = record(goal, "EXACT" if hit.attained else "LIMIT",
                                      z, z, (hit.i, hit.j))
                check(lower == hit.value, goal)
                upper = lower
                if not hit.attained:
                    upper, delta = record(goal, "INTERIOR", w, w, (hit.i, hit.j))
                check(0 <= upper - lower <= F(1, 10**8), goal)
                check(delta == 0 if goal == "EQUAL" else initial * delta < 0, goal)
                shocks.append(dict(**key, goal=goal, initial_usd=usd(initial), inf_t=rat(lower),
                                   attained=int(hit.attained), feasible_t=rat(upper), status="POSSIBLE"))
    coords = [dict(vector_id=ref, **{f"z{j}": rat(v) for j, v in enumerate(z)})
              for z, ref in vectors.items()]
    return dict(ranges=ranges, thresholds=shocks, witnesses=witnesses, vectors=coords)


def run(root, out):
    tables = analyze(value_books(root, load_pins()))
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=[*rows[0], "scope"], lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow(dict(**row, scope=SCOPE))
    result = dict(scope=SCOPE, rule="FLOOR", market="US", end="2020-02-03", masks=16384,
                  rows={name: len(rows) for name, rows in tables.items()}, policy="STRICT",
                  submission="STOP", transition="STOP", S09_M2="STOP", new_observations=0,
                  slots_not_granted=72, authorization="NOT_GRANTED", actual_execution="UNKNOWN",
                  depth="UNKNOWN", actual_credit="UNKNOWN", actual_available="UNKNOWN",
                  annual_M_risk="UNKNOWN", continuation=False)
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    hashes = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
              for p in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("".join(hashes), encoding="utf-8")


def row(root, pair, payout, left, right=None):
    """Маска, ID вектора или список 14 коэффициентов по порядку битов"""
    def resolve(token):
        if token.isdigit():
            return mask_vector(int(token))
        if "," in token:
            return tuple(map(F, token.split(",")))
        with (HERE / "output/vectors.csv").open(encoding="utf-8") as file:
            item, = (r for r in csv.DictReader(file) if r["vector_id"] == token)
        return tuple(F(item[f"z{j}"]) for j in range(14))

    check(pair in PAIRS and payout in PAYOUTS, "pair or payout")
    books = value_books(root, load_pins())
    result: dict[str, object] = dict(pair=pair, payout=payout, scope=SCOPE)
    values = []
    for m, token in zip(pair.split("-"), (left, right or left), strict=True):
        book = books[m, payout]
        coeff = resolve(token)
        x, i, nav = at(book, coeff)
        sizes = book.plan.cells[i].sizes
        values.append(nav)
        result[m] = dict(vector=token, expense_increase_usd=usd(x), cell=i,
                         orders={s: n for (s, _, _), n in zip(book.plan.orders, sizes, strict=True)},
                         saved_fees_usd=usd(book.offsets[i] - book.base), nav_usd=usd(nav))
    result["difference_usd"] = usd(values[0]-values[1])
    return result


if __name__ == "__main__":
    if sys.argv[2] == "--row":
        print(json.dumps(row(Path(sys.argv[1]), *sys.argv[3:]), indent=2))
    else:
        run(Path(sys.argv[1]), Path(sys.argv[2]))
