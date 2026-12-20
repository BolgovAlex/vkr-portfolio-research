"""Независимая сверка двух порогов Келли и четырех срезов штаба R18"""

import argparse
import csv
import hashlib
import io
import json
import struct
import subprocess
from collections import Counter, defaultdict
from fractions import Fraction as Q
from itertools import combinations
from math import ceil, floor

CLI = argparse.ArgumentParser(description=__doc__)
CLI.add_argument("--rev", default="2feefa75968a1eda3e72d0c297e13a628627d678")
REV = CLI.parse_args().rev
HQ = "research/hq_reviews/r17/"
R18 = "research/hq_reviews/r18/"
POLICY = "research/mop_dynamic_policy/"
N2 = POLICY + "lot_boundary_n2/package/"
D22 = "research/individual_d22/"
FEE = Q(3, 10000)
SCALE = 10**38


def git(path):
    return subprocess.check_output(["git", "show", f"{REV}:{path}"])


def table(path):
    return list(csv.DictReader(io.StringIO(git(path).decode())))


def lookup(rows, *columns):
    result = {}
    for row in rows:
        key = tuple(row[c] for c in columns)
        assert key not in result, key
        result[key] = row
    return result


def ln_bounds(x):
    # Ряд Тейлора для ln(1+z) с геометрической границей хвоста
    z = x - 1
    assert abs(z) < Q(1, 100)
    center = sum((-1) ** (n + 1) * z**n / n for n in range(1, 9))
    tail = abs(z) ** 9 / (9 * (1 - abs(z)))
    return floor(SCALE * (center - tail)), ceil(SCALE * (center + tail))


def kelly():
    rows = lookup(table(R18 + "kelly.csv"), "signal", "rounding", "current")
    decisions = lookup(table(N2 + "decisions.csv"), "model", "signal")
    packets = lookup(table("S09_M4/packets.csv"), "model", "signal")
    archived = lookup(
        (r for r in table(N2 + "intervals.csv") if r["direction"] == "up"),
        "model",
        "signal",
        "security_id",
    )
    for date, paper, comparator, boundary in (
        ("2019-12-31", "FE", "ED", 149),
        ("2020-04-30", "CHRW", "WMT", 88),
    ):
        cert = json.loads(git(f"S09_M4/certificates/H_{date}.json"))
        state = cert["state"]
        n2 = decisions["H", date]
        packet = packets["H", date]
        nav = Q(n2["nav_usd"])
        assert nav == Q(packet["nav"]) == Q(state["nav_usd"])
        assert Q(n2["buy_scale"]) == Q(packet["archive_scale"]) == Q(packet["control_scale"]) == 1
        assert Q(n2["cash_usd"]) == Q(packet["cash"])
        assert max(Q(packet[x]) for x in ("archive_reserve", "control_reserve")) <= Q(packet["cash"])
        ids = state["ids"] + state["outside"]
        w = [Q(archived["H", date, k]["saved_weight"]) for k in ids]
        position = [archived["H", date, k] for k in ids]
        price = [Q(p["mark_price_usd"]) for p in position]
        held = [Q(p["held"]) for p in position]
        assert len(w) in (16, 17) and not any(w[16:]) and min(w) >= 0
        i, j = (state["tickers"].index(t) for t in (paper, comparator))
        shares = w[i] * nav / price[i]
        assert floor(shares) == boundary
        for c in cert["cases"]:
            r = rows.pop((date, c["rounding"], c["current"]))
            assert r["ticker"] == paper and r["comparator"] == comparator
            current = [q * p / nav for q, p in zip(held, price)]
            if c["current"] == "binary64":
                current = [Q(float(v)) for v in current]
            assert current == list(map(Q, c["current_weights"]))
            turnover = sum(abs(a - b) for a, b in zip(w, current))
            a0 = 1 - FEE * turnover
            port = Q(4, 5) * a0 - sum(w)
            name = [a0 / 10 - v for v in w[:16]]
            feasible = min(port, *name) >= 0
            assert feasible == (paper == "FE") == (r["archive_feasible"] == "1")
            assert port == Q(r["archive_total_slack"])
            assert min(name) == Q(r["archive_min_name_slack"])
            assert sum(current[16:]) == Q(r["archive_exit_weight"])
            assert turnover == Q(r["archive_turnover"]) and min(w) == Q(r["archive_min_weight"])
            violators = "|".join(k for k, m in zip(state["tickers"], name) if m < 0)
            assert violators == r["archive_violating_names"] == ("" if paper == "FE" else "INCY")
            box = [tuple(map(Q, b)) for b in c["x_bounds"]]
            al, ah = map(Q, c["after_fee"])
            assert 0 < al <= ah and all(0 <= l <= h for l, h in box)
            for k in (i, j):
                assert name[k] > 0 and current[k] < min(w[k], box[k][0]) and box[k][1] < al / 10
            assert Q(r["archive_shares"]) == shares and Q(r["held"]) == held[i]
            low_shares, high_shares = [x * nav / price[i] for x in box[i]]
            assert Q(r["optimum_shares_lower"]) <= low_shares <= high_shares <= Q(r["optimum_shares_upper"])
            assert floor(low_shares) == floor(high_shares) == boundary - 1
            assert boundary - held[i] == Q(r["archive_sent"]) == Q(position[i]["submitted_signed_before"])
            assert boundary - 1 - held[i] == Q(r["control_sent"])
            matrix = cert["matrices"][c["rounding"]]
            raw = b"".join(struct.pack("<d", x) for s in matrix for x in s)
            assert hashlib.sha256(raw).hexdigest() == c["sha256"]
            lg_low, lg_high, marginal, m0 = [], [], [], []
            optimum_margin_low, optimum_margin_high = 0, 0
            for numbers in matrix:
                x = list(map(Q, numbers))
                g0 = a0 + sum(y * v for y, v in zip(x, w))
                assert g0 > Q(1, 10**9)
                gl = al + sum(t * (l if t >= 0 else h) for t, (l, h) in zip(x, box))
                gh = ah + sum(t * (h if t >= 0 else l) for t, (l, h) in zip(x, box))
                lg_low.append(ln_bounds(gl / g0)[0])
                lg_high.append(ln_bounds(gh / g0)[1])
                d = x[j] - x[i]
                marginal.append(d / g0)
                opt_difference = (d / gl, d / gh)
                optimum_margin_low += floor(SCALE * min(opt_difference))
                optimum_margin_high += ceil(SCALE * max(opt_difference))
                m0.append(g0)
            assert len(matrix) == 60 and len(matrix[0]) == 16
            assert optimum_margin_low <= 0 <= optimum_margin_high
            assert (
                0
                < Q(r["log_diff_lower"])
                <= Q(sum(lg_low), 60 * SCALE)
                <= Q(sum(lg_high), 60 * SCALE)
                <= Q(r["log_diff_upper"])
            )
            assert 0 < Q(r["gradient_diff_lower"]) <= sum(marginal) / 60 <= Q(r["gradient_diff_upper"])
            assert 0 < Q(r["archive_min_gross_lower"]) <= min(m0)
    assert not rows
    print("PASS 8 интервалов по 60 сценариям, оба порога, касса и допустимость")


def bounds(volume):
    panel = defaultdict(dict)
    for r in volume:
        group = panel[r["year"], r["security_id"], r["lag"]]
        assert r["series"] not in group
        group[r["series"]] = (int(r["signed_order"]), r["lag_volume"])
    rows = [r for r in table(POLICY + "a24_r17/output_2019_2020_bounds.csv") if r["series_y"]]
    sign_rows = []
    revoked = None
    for r in rows:
        totals = [0] * 4
        reported, flexible, used = 0, 0, 0
        for (year, cusip, day), group in panel.items():
            if year != r["year"]:
                continue
            x, y = r["series_x"], r["series_y"]
            if not ({x, y} <= group.keys() if r["support"] == "common" else {x, y} & group.keys()):
                continue
            if x in group and y in group:
                assert group[x][1] == group[y][1]
            v = group[x][1] if x in group else group[y][1]
            used += 1
            a, b = (group.get(s, (0, ""))[0] for s in (x, y))
            side, metric = r["side"], r["metric"]
            sign = {"buy": 1, "sell": -1}.get(side)
            aa, bb = (max(0, q * sign) if sign else abs(q) for q in (a, b))

            def cut(n, k):
                return int(n > k) if metric == "count" else max(0, n - k)

            bps = int(r["b"])
            focus = (year, cusip, day, x, y, r["support"], r["regime"], side, metric, bps)
            if r["regime"] == "conditional_Q" and v != "":
                cap = int(v) * bps // 10000
                d = cut(aa, cap) - cut(bb, cap)
                contribution = [d] * 4
                if focus == (
                    "2020",
                    "CUSIP.302130109",
                    "2020-03-30",
                    "A",
                    "B",
                    "full",
                    "conditional_Q",
                    "buy",
                    "volume",
                    1,
                ):
                    reported = d
                    flexible = (min(0, aa - bb), max(0, aa - bb))
            else:
                ds = [cut(aa, k) - cut(bb, k) for k in (0, max(0, aa - 1), aa, max(0, bb - 1), bb)]
                contribution = [min(ds), max(ds), -cut(bb, 0), cut(aa, 0)]
            totals = [v + z for v, z in zip(totals, contribution)]
        assert used == int(r["keys"])
        assert totals == [
            int(r[k]) for k in ("shared_min", "shared_max", "independent_min", "independent_max")
        ], r
        if totals[0] > 0 or totals[1] < 0:
            sign_rows.append(r)
        if flexible != 0:
            assert revoked is None
            revoked = [(totals[i], totals[i] - reported + flexible[i]) for i in range(2)]
    assert len(rows) == 576 and len(sign_rows) == 12
    assert table(R18 + "signs.csv") == sign_rows
    assert revoked == [(-2081, -2105), (-107, 13)]
    return revoked


def orders(volume):
    q = lookup(
        (r for r in volume if r["year"] == "2020" and r["series"] in ("B", "C", "D")),
        "series",
        "signal",
        "security_id",
    )
    sent = lookup(
        (r for r in table(HQ + "packets.csv") if r["rule"] == "archive" and r["sent"] != "0"),
        "model",
        "signal",
        "security_id",
    )
    order_rows = lookup(table(R18 + "orders.csv"), "series", "signal", "security_id")
    cash = lookup(table(R18 + "cash.csv"), "series", "signal")
    scales = lookup(
        (r for r in table(HQ + "limits.csv") if r["rule"] == "archive" and r["scenario"] == "start"),
        "model",
        "signal",
    )
    assert len(q) == len(sent) == len(order_rows) == 465 and order_rows.keys() == q.keys()
    reserve = Counter()
    inverse = {"B": "B", "C": "H", "D": "M"}
    for (s, day, cusip), draft in order_rows.items():
        assert set(draft) == {
            "series",
            "signal",
            "security_id",
            "lag",
            "execution",
            "signed_order",
            "mark_usd",
            "limit_usd",
        }
        ref = q[s, day, cusip]
        l = sent.pop((inverse[s], day, cusip))
        n = int(draft["signed_order"])
        assert n == int(l["sent"]) == int(ref["signed_order"])
        assert draft["lag"] == ref["lag"] < day < draft["execution"] == ref["execution"] <= "2021-12-31"
        mark, limit = Q(draft["mark_usd"]), Q(draft["limit_usd"])
        assert mark == Q(l["mark"]) and limit == Q(l["limit"])
        price_in_cents = floor(105 * mark) if n > 0 else ceil(95 * mark)
        assert Q(price_in_cents, 100) == limit
        reserve[s, day] += max(0, n) * (1 + FEE) * limit
    assert not sent and len(cash) == 36 and cash.keys() == reserve.keys()
    for (s, day), cost in reserve.items():
        f = scales[inverse[s], day]
        assert cost == Q(f["sent_reserve_usd"])
        assert Q(cash[s, day]["cash_after_reserve_usd"]) == Q(f["cash_usd"]) - cost >= 0
    assert min(Q(r["cash_after_reserve_usd"]) for r in cash.values()) == Q("226.748953")


def dividends():
    events = lookup(table(HQ + "events.csv"), "security_id", "ex_date_queue")
    units = lookup(table(HQ + "windows.csv"), "security_id", "ex_date", "series")
    scenarios = lookup(
        table(D22 + "scenarios.csv"), "security_id", "ex_date_queue", "series", "shift_sessions"
    )
    windows = lookup(table(D22 + "windows_result.csv"), "security_id", "ex_date_queue", "series")
    assert len(events) == 30 and len(units) == len(windows) == 120 and len(scenarios) == 840
    totals = Counter()
    amounts = {}
    for (cusip, day, series), w in units.items():
        e = events[cusip, day]
        rate = Q(e["gross_usd_per_historical_share"])
        row = windows[cusip, day, series]
        assert row["record_status"] == e["record_status"]
        opening = int(w["opening_units"])
        tags = ("m3", "m2", "m1", "ex", "p1", "p2", "p3")
        trade_counts = [int(w[k]) for k in tags]
        assert trade_counts == [int(row[k]) for k in tags] and opening == int(row["opening_units"])
        level = [opening + sum(trade_counts[:i]) for i in range(8)]
        assert int(row["units_after_p3"]) == level[-1] >= 0
        for i, k in enumerate(range(-3, 4)):
            z = scenarios.pop((cusip, day, series, str(k)))
            gross = rate * level[i]
            assert level[i] == int(z["units_before_assumed_ex"]) == int(row[f"units_shift_{k}"])
            assert gross == Q(z["conditional_gross_usd"]) == Q(row[f"gross_shift_{k}"])
            assert gross - rate * level[3] == Q(z["difference_from_central_usd"])
            assert z["account_credit_time"] == z["account_available_amount"] == "UNKNOWN"
            amounts[cusip, day, series, k] = gross
        totals[series] += rate * level[3]
    assert not scenarios
    claims = lookup(
        (
            r
            for r in table(POLICY + "observed_revaluation_a25/output/cash_events.csv")
            if r["type"] == "dividend_entitlement"
        ),
        "model",
        "security_id",
        "effective_date",
    )
    key = "CUSIP.205887102", "2020-08-03"
    effect = {}
    for s, model in [("C", "H"), ("D", "M")]:
        before, after = (amounts[(*key, s, i)] for i in (0, 1))
        c = claims[(model, *key)]
        assert before == Q(c["usd_per_share"]) * int(c["units_before_ex"]) == Q(c["amount_usd"])
        assert after == 0
        effect[s] = (before, after)
    pair_minmax = lookup(table(D22 + "pair_bounds.csv"), "series_left", "series_right")
    for s, t in combinations("ABCD", 2):
        vs = [[amounts[(*key, s, k)] - amounts[(*key, t, k)] for k in range(-3, 4)] for key in events]
        expected = pair_minmax[s, t]
        assert (sum(map(min, vs)), sum(map(max, vs))) == (
            Q(expected["minimum_difference_usd"]),
            Q(expected["maximum_difference_usd"]),
        )
    start = totals["C"] - totals["D"]
    shifted = start - effect["C"][0] + effect["D"][0]
    assert (start, shifted) == (Q("-1.7975"), Q("6.49"))
    return effect, start, shifted


def main():
    pins = json.loads(git(R18 + "inputs.json"))
    for path, sha in pins.items():
        assert hashlib.sha256(git(path)).hexdigest() == sha, path
    kelly()
    volume = table(HQ + "volume_2019_2020.csv")
    orders(volume)
    expd = bounds(volume)
    cag, start, shifted = dividends()
    published = table(R18 + "checks.csv")
    result = [(a, b, b - a) for a, b in [*expd, cag["C"], cag["D"], (start, shifted)]]
    assert result == [tuple(Q(r[k]) for k in ("reference", "changed", "difference")) for r in published]
    print(
        f"PASS {len(pins)} хеша, 576 границ, 465 заявок, 36 резервов, 840 сценариев, шесть пар и пять сверок"
    )


if __name__ == "__main__":
    main()
