"""Две покупки H, у которых смена целого количества возникает до кассовой отсечки"""
import argparse
import csv
import hashlib
import io
import json
import struct
from fractions import Fraction as F
from math import floor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
N2 = "research/mop_dynamic_policy/lot_boundary_n2/package/"
PINS = json.loads((HERE / "inputs.json").read_bytes())
FEE = F(3, 10_000)
FOCUS = {"2019-12-31": ("FE", "ED"), "2020-04-30": ("CHRW", "WMT")}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    data = (ROOT / path).read_bytes()
    check(hashlib.sha256(data).hexdigest() == PINS[path], path)
    return data


def table(path, day):
    return [r for r in csv.DictReader(io.StringIO(read(path).decode()))
            if r["model"] == "H" and r["signal"] == day]


def directed(v, side, places=24):
    """На нижнем конце side = -1, на верхнем +1"""
    scale = 10 ** places
    k = -side * floor(-side * v * scale)
    return ("-" if k < 0 else "") + f"{abs(k) // scale}.{abs(k) % scale:0{places}d}"


def log_bound(g, archive, side):
    u = (g - archive) / (g + archive)
    poly = 2 * (u + u**3 / 3 + u**5 / 5)
    error = 2 * abs(u)**7 / (7 * (1 - u*u))
    return poly + side * error


def mean_bound(values, side):
    # Округление наружу на каждом сценарии до суммирования дробей
    return directed(sum(F(directed(v, side, 30)) for v in values) / len(values), side)


def compare(matrix, box, capital, w, a, i, j):
    check(len(matrix) == 60 and all(len(r) == 16 for r in matrix), "размерности")
    lo, hi, diff, gross = [], [], [], []
    for row in matrix:
        returns = list(map(F, row))
        g = a + sum(r * v for r, v in zip(returns, w))
        left, right = capital
        for r, (l, h) in zip(returns, box):
            left += min(r*l, r*h)
            right += max(r*l, r*h)
        check(g >= F(1, 10**9) and right >= left > 0, "сценарный капитал")
        gross.append(g)
        lo.append(log_bound(left, g, -1))
        hi.append(log_bound(right, g, 1))
        diff.append((returns[j] - returns[i]) / g)
    return dict(archive_min_gross_lower=directed(min(gross), -1),
                log_diff_lower=mean_bound(lo, -1), log_diff_upper=mean_bound(hi, 1),
                gradient_diff_lower=mean_bound(diff, -1), gradient_diff_upper=mean_bound(diff, 1))


def evaluate(day):
    target, other = FOCUS[day]
    data = json.loads(read(f"S09_M4/certificates/H_{day}.json"))
    state = data["state"]
    ids, tickers, nav = state["ids"], state["tickers"], F(state["nav_usd"])
    check(state["model"] == "H" and state["day"] == day and len(ids) == len(set(ids)) == 16, day)
    i, j = tickers.index(target), tickers.index(other)
    decision, = table(N2 + "decisions.csv", day)
    packet, = table("S09_M4/packets.csv", day)
    check(F(decision["nav_usd"]) == nav == F(packet["nav"]) and packet["status"] == "PASS", "NAV")
    check(F(decision["buy_scale"]) == F(packet["archive_scale"]) == F(packet["control_scale"]) == 1,
          "кассовая отсечка")
    positions = state["positions"]
    outside = state["outside"]
    check(set(ids).isdisjoint(outside) and set(positions) == set(ids + outside), "состав")
    n2 = table(N2 + "intervals.csv", day)
    check(len(n2) == len({(r["security_id"], r["direction"]) for r in n2}) == 2*len(positions),
          "направления N2")
    for row in n2:
        key = row["security_id"]
        pos = positions[key]
        check(row["direction"] in ("up", "down") and
              (row["forecast_support"] == "True") == (key in ids) and
              F(row["held"]) == pos["held"] and F(row["mark_price_usd"]) == F(pos["price"]) and
              F(row["saved_weight"]) == F(pos["archived_weight"]) and
              F(row["raw_signed_before"]) == pos["raw_delta"] and
              F(row["submitted_signed_before"]) == pos["submitted"], key)
    w = [F(positions[k]["archived_weight"]) for k in ids]
    check(all(F(positions[k]["archived_weight"]) == 0 for k in outside), "выходы")
    pos = positions[ids[i]]
    price = F(pos["price"])
    archived = w[i] * nav / price
    lot, = (r for r in table("S09_M4/lots.csv", day) if r["security_id"] == ids[i])
    change, = (r for r in table("S09_M4/changes.csv", day) if r["security_id"] == ids[i])
    check(lot == change and lot["ticker"] == target and lot["classification"] == "BUY" and
          F(lot["archived_shares"]) == archived and
          floor(archived) - pos["held"] == pos["submitted"] == int(lot["archive_sent"]), "покупка")
    cases = data["cases"]
    check(len(cases) == 4 and {(c["rounding"], c["current"]) for c in cases} ==
          {(r, m) for r in ("once", "separate") for m in ("exact", "binary64")}, "четыре случая")
    for c in cases:
        rounding, mode = c["rounding"], c["current"]
        check(c["status"] == "PASS" and c["model"] == "H" and c["day"] == day and c["ids"] == ids,
              "сертификат")
        matrix = data["matrices"][rounding]
        raw = b"".join(struct.pack("<d", x) for row in matrix for x in row)
        check(hashlib.sha256(raw).hexdigest() == c["sha256"], "матрица")
        current = {k: v["held"]*F(v["price"])/nav for k, v in positions.items()}
        if mode == "binary64":
            current = {k: F(float(z)) for k, z in current.items()}
        exits = sum(current[k] for k in outside)
        check([current[k] for k in ids + outside] == list(map(F, c["current_weights"])), "исходные доли")
        t = exits + sum(abs(v-current[k]) for k, v in zip(ids, w))
        a = 1 - FEE*t
        total = F(4, 5)*a-sum(w)
        names = [a/10-v for v in w]
        tight = names.index(min(names))
        box = [tuple(map(F, b)) for b in c["x_bounds"]]
        check(len(box) == 16 and all(0 <= l <= h for l, h in box), "интервалы")
        capital = tuple(map(F, c["after_fee"]))
        check(0 < capital[0] <= capital[1] and a > 0, "капитал")
        for idx in (i, j):
            check(c["face"][idx] == "buy" and current[ids[idx]] < min(w[idx], box[idx][0]) and
                  names[idx] > 0 and box[idx][1] < capital[0]/10, "две внутренние покупки")
        low, high = (v*nav/price for v in box[i])
        check(floor(low) == floor(high) == floor(archived)-1 and
              floor(low)-pos["held"] == int(lot["control_sent"]), "целая ячейка")
        stats = compare(matrix, box, capital, w, a, i, j)
        yield dict(signal=day, ticker=target, comparator=other, rounding=rounding, current=mode,
                   held=pos["held"], archive_shares=archived, optimum_shares_lower=directed(low, -1),
                   optimum_shares_upper=directed(high, 1), archive_sent=pos["submitted"],
                   control_sent=lot["control_sent"], archive_exit_weight=exits,
                   archive_turnover=t, archive_min_weight=min(w), archive_total_slack=total,
                   archive_tightest=tickers[tight], archive_min_name_slack=names[tight],
                   archive_violating_names="|".join(s for s, m in zip(tickers, names) if m < 0),
                   archive_feasible=int(min(min(w), total, min(names)) >= 0), **stats)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    rows = [r for day in FOCUS for r in evaluate(day)]
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    raw = stream.getvalue().encode()
    file = HERE / "kelly.csv"
    if args.write:
        file.write_bytes(raw)
    check(file.read_bytes() == raw, "байты kelly.csv")
    print(file.name, len(rows), hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
