"""Денежная сверка одного входа R22 и готового доказательства, без поиска"""

import csv
import hashlib
import json
import sys
from fractions import Fraction as Q
from pathlib import Path


class Unknown(Exception):
    """Недостаточно данных для сверки"""


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def positions(path):
    data = rows(path)
    index = {r["security_id"]: r for r in data}
    check(len(index) == len(data), f"{path.name} duplicate")
    return index


def snapshot(folder):
    state, = rows(folder / "state.csv")
    model, signal = state["model"], state["signal"]
    manifest = json.loads(Path(__file__).with_name("inputs.json").read_bytes())["kit_sha256"]
    for name in ("state.csv", "marks.csv", "holdings.csv", "forecast.json"):
        key = f"{model}_{signal}/{name}"
        check(hashlib.sha256((folder / name).read_bytes()).hexdigest() == manifest.get(key), key)

    forecast = json.loads((folder / "forecast.json").read_bytes())
    ids = forecast["ids"]
    marks = positions(folder / "marks.csv")
    held = positions(folder / "holdings.csv")
    active = {s for s, r in marks.items() if r["active"] == "1"}
    check(len(ids) == len(active) == 16 and set(ids) == active <= held.keys(), "active keys")
    check(forecast["signal"] == signal and all(m["signal"] == signal for m in marks.values()), "signal")

    qty, price = {}, {}
    for s, row in held.items():
        check((row["model"], row["signal"]) == (model, signal), f"{s} book")
        qty[s] = int(row["held_shares"])
        price[s] = Q(marks[s]["mark_usd"])
        check(qty[s] >= 0 and (s in active or qty[s] > 0), f"{s} shares")
        check(price[s] == Q(row["mark_usd"]) > 0, f"{s} mark")
    value = sum(qty[s] * price[s] for s in held)
    cash = [Q(state[k]) for k in ("settled_usd", "unsettled_usd", "rights_usd")]
    nav = sum(cash) + value
    check(min(cash) >= 0 and nav == Q(state["nav_usd"]) > 0, "NAV")
    if signal == "2019-12-31":
        check(cash == [100000, 0, 0] and value == 0, "initial state")
    return model, signal, ids, qty, price, nav, value


def bounds(pair):
    low, high = map(Q, pair)
    check(low <= high, "reversed interval")
    return low, high


def audit_mode(proof, ids, qty, price, nav):
    c = {s: qty[s] * price[s] / nav for s in qty}
    if proof["current"] == "binary64":
        c = {s: Q(float(w)) for s, w in c.items()}
    exits = sum((c[s] for s in qty.keys() - set(ids)), Q(0))
    check(list(map(Q, proof["c"])) == [c[s] for s in ids] and exits == Q(proof["e"]), "current")
    capital = Q(proof["A"])
    check(0 < capital <= 1, "capital")
    cap = capital / 10
    x = list(map(bounds, proof["x"]))
    face = proof["face"]
    lam_lo, lam_hi = bounds(proof["lambda"])
    h_lo, h_hi = bounds(proof["h"])
    check(lam_lo > 0 and h_lo > 0, "multipliers")
    buys = [i for i, label in enumerate(face) if label == "buy"]
    radius = Q(1, 10**24)
    centers = {}
    margins = []
    fields = zip(ids, face, x, proof["g"], proof["hold_margin"], strict=True)
    for i, (s, label, (lo, hi), g, slack) in enumerate(fields):
        check(0 <= lo <= hi <= cap, f"{s} cap")
        centers[s] = (lo + hi) / 2
        g_lo, g_hi = bounds(g)
        if label == "hold":
            check(0 < lo == hi == c[s] < cap and qty[s] > 0, f"{s} position")
            margin = h_lo - max(g_hi - lam_lo, lam_hi - g_lo)
            check(margin > 0 and margin == Q(slack), f"{s} hold sign")
            margins.append(margin)
        elif label == "zero":
            check(hi == 0 and g_hi < lam_lo + (h_lo if not c[s] else -h_hi), f"{s} zero")
        elif label in ("cap+", "cap-"):
            sign = 1 if label == "cap+" else -1
            check(lo == hi == cap and sign * (cap - c[s]) > 0, f"{s} cap side")
            check(g_lo > lam_hi + (h_hi if sign == 1 else -h_lo), f"{s} cap sign")
        else:
            check(label == "buy" and c[s] < lo and hi < cap, f"{s} buy")
            scale = len(buys) - 1 if i == buys[-1] else 1
            check(hi - lo == 2 * scale * radius, f"{s} radius")
            check(g_lo <= lam_hi + h_hi and g_hi >= lam_lo + h_lo, f"{s} stationarity")

    # Все переменные доли растут относительно исходных, их сумма фиксирована
    # Поэтому оборот одинаков во всей доказанной области на грани
    check(sum(centers.values()) == 8 * cap, "exposure")
    turnover = sum(abs(centers.get(s, 0) - c[s]) for s in c)
    fee = Q(3, 10000) * nav * turnover
    check(turnover == Q(proof["T"]) and nav - fee == capital * nav, "turnover or fee")
    return {"exit_weight": str(exits), "turnover": str(turnover), "fee_usd": str(fee),
            "min_hold_margin": str(min(margins)) if margins else None}


def audit(folder, output):
    model, signal, ids, qty, price, nav, value = snapshot(folder)
    proofs = json.loads((output / "proof.json").read_bytes())
    modes = {(p["interp"], p["current"]) for p in proofs}
    wanted = {(i, c) for i in ("separate", "once") for c in ("exact", "binary64")}
    check(len(proofs) == len(modes) and modes <= wanted, "invalid mode")
    if modes != wanted:
        raise Unknown(f"missing proof {sorted(wanted - modes)}")
    checks = {}
    for p in proofs:
        name = f'{p["interp"]}_{p["current"]}'
        try:
            checks[name] = audit_mode(p, ids, qty, price, nav)
        except ValueError as exc:
            raise ValueError(f"{name} {exc}") from exc
    check(all(p["face"] == proofs[0]["face"] for p in proofs), "inconsistent face")

    expected = {s: ("CELL", 0) for s in qty.keys() - set(ids)}
    for i, s in enumerate(ids):
        if all(p["face"][i] == "hold" for p in proofs):
            expected[s] = ("HOLD", qty[s])
        else:
            lo = min(Q(p["x"][i][0]) for p in proofs)
            hi = max(Q(p["x"][i][1]) for p in proofs)
            n = (nav * lo) // price[s]
            if not (n * price[s] <= nav * lo <= nav * hi < (n + 1) * price[s]):
                raise Unknown(f"{s} ambiguous cell")
            expected[s] = ("CELL", n)
    targets = positions(output / "targets.csv")
    check(targets.keys() == expected.keys(), "target keys")
    for s, (status, n) in expected.items():
        t = targets[s]
        check((t["model"], t["signal"], t["rule_status"], t["target_shares"]) ==
              (model, signal, status, str(n)), f"{s} target")
    return {"status": "PASS", "model": model, "signal": signal, "nav_usd": str(nav),
            "stock_usd": str(value), "checks": checks, "targets": len(targets),
            "exits": len(targets) - len(ids), "holds": sorted(s for s in qty if expected[s][0] == "HOLD")}


if __name__ == "__main__":
    try:
        source, result = map(Path, sys.argv[1:])
        print(json.dumps(audit(source, result), sort_keys=True))
    except (Unknown, OSError, KeyError, ValueError, TypeError, ArithmeticError, csv.Error) as exc:
        missing = isinstance(exc, (Unknown, OSError, KeyError))
        print(json.dumps({"status": "UNKNOWN" if missing else "STOP", "input": Path(sys.argv[1]).name if len(sys.argv) > 1 else None,
                          "error": str(exc)}))
        sys.exit(3 if missing else 2)
