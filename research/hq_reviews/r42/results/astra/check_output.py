"""Авторская сверка всех точек с направленным округлением Decimal"""
from collections import Counter
from decimal import Decimal as D, localcontext, ROUND_CEILING, ROUND_FLOOR
from functools import lru_cache
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inputs import ASTRA, HERE, checked, digest, rows

KEY = ("interpolation", "forecast", "pair", "security_id", "trade_side")
EPS = D("1e-36")


def verify(ok, reason):
    if not ok:
        raise ValueError(f"STOP {reason}")


def expand(records):
    labels = {}
    last = {}
    for r in records:
        k = tuple(r[name] for name in KEY)
        a, b = int(r["first_depth"]), int(r["last_depth"])
        end, prev = last.get(k, (-1, None))
        verify(a == end+1 and a <= b and prev != r["sign"], "gap, overlap or nonmaximal run")
        for d in range(a, b+1):
            labels[*k, d] = r["sign"]
        last[k] = b, r["sign"]
    verify(len(labels) == 20172 and len(last) == 228, "coverage")
    return labels


@lru_cache(maxsize=40000)
def log_band(values, nav, loss):
    bounds = []
    with localcontext() as ctx:
        ctx.prec = 70
        for direction in (-1, 1):
            edge = ROUND_FLOOR if direction < 0 else ROUND_CEILING
            ctx.rounding = edge
            delta = EPS*direction
            v = nav+delta
            # При вычитании потери направление округления частного меняется
            ctx.rounding = ROUND_CEILING if direction < 0 else ROUND_FLOOR
            shift = loss/v
            ctx.rounding = edge
            total = D(1)
            for g in values:
                corrected = g+delta-shift
                if corrected <= 0:
                    return None
                total *= corrected
            log = total.ln()
            bounds.append(log.next_minus() if direction < 0 else log.next_plus())
    return tuple(bounds)


def compare_logs(a, b):
    if a is None or b is None:
        return "UNKNOWN"
    if a[0] > b[1]:
        return "POS"
    if a[1] < b[0]:
        return "NEG"
    return "UNKNOWN"


def check(root, out):
    _, data = checked(root)
    result = json.loads((out/"result.json").read_bytes())
    verify(result["submission"] == "STOP" and result["actual_execution"] == result["actual_depth"]
           == result["realized"] == "UNKNOWN", "scope")
    for name, pin in result["output_sha256"].items():
        verify(digest((out/name).read_bytes()) == pin, "hash "+name)

    def table(name):
        return rows((out/(name+".csv")).read_bytes())

    both = expand(table("sign_runs"))
    old = expand(table("one_sided_runs"))
    nav = {r["portfolio"]: D(r["nav_before_usd"]) for r in rows(data[ASTRA+"books.csv"])}
    series = {}
    for r in rows(data[ASTRA+"scenarios.csv"]):
        k = r["interpolation"], r["forecast"], r["portfolio"]
        series.setdefault(k, []).append(D(r["multiplier"]))
    verify(len(series) == 12 and all(len(v) == 60 for v in series.values()), "scenarios")
    groups = {k: tuple(v) for k, v in series.items()}
    depths = rows(data[HERE+"inputs/common.csv"])
    seen = set()
    for mode, forecast in product(("once", "separate"), "HB"):
        base = {p: log_band(groups[mode, forecast, p], nav[p], D(0)) for p in "HBM"}
        for row in depths:
            band = {p: log_band(groups[mode, forecast, p], nav[p], D(row[p+"_loss_usd"])) for p in "HBM"}
            for pair in ("B-H", "B-M", "H-M"):
                p, q = pair.split("-")
                key = mode, forecast, pair, row["security_id"], row["trade_side"], int(row["depth_shares"])
                verify(key not in seen and both[key] == compare_logs(band[p], band[q])
                       and old[key] == compare_logs(band[p], base[q]), f"sign {key}")
                seen.add(key)
    verify(seen == both.keys() == old.keys() and result["signs"] == {s: list(both.values()).count(s)
           for s in ("POS", "NEG", "ZERO", "UNKNOWN")}, "key set or counts")
    changes = Counter()
    for r in table("issues"):
        k = tuple(r[name] for name in KEY)
        keys = [(*k, d) for d in range(int(r["depths"]))]
        n0 = sum(old[t] == "NEG" for t in keys)
        n1 = sum(both[t] == "NEG" for t in keys)
        state = "PERSISTS" if n1 else "DISAPPEARS" if n0 else "NO_REVERSAL"
        verify(n0 == int(r["one_sided_neg"]) and n1 == int(r["common_neg"])
               and state == r["reversal"] and n0-n1 == int(r["changed"]), f"issue {k}")
        changes[state] += 1
    verify(sum(changes.values()) == 228, "issues")
    print("PASS", len(seen), dict(Counter(both.values())), "one-sided", dict(Counter(old.values())),
          dict(changes), "different signs between interpolations",
          sum(s != both["once", *k[1:]] for k, s in both.items() if k[0] == "separate"))


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
