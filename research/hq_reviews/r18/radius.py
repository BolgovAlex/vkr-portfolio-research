"""Точные границы переоценки при фиксированных и произвольных исполнениях"""

import argparse
import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction as F
from itertools import product
from math import floor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PINS = json.loads((HERE / "inputs.json").read_bytes())
HQ = "research/hq_reviews/r17/"
POLICY = "research/mop_dynamic_policy/"
A25 = POLICY + "observed_revaluation_a25/output/"
N4 = POLICY + "robust_buy_reduction_n4/results/"
FEE, PORT, NAME = F(3, 10000), F(4, 5), F(1, 10)
ALL = "ALL"


def need(ok, what):
    if not ok:
        raise ValueError(what)


def read(path):
    data = (ROOT / path).read_bytes()
    need(hashlib.sha256(data).hexdigest() == PINS[path], path)
    return list(csv.DictReader(io.StringIO(data.decode("utf8"))))


def index(rows, *cols):
    result = {}
    for row in rows:
        key = tuple(row[c] for c in cols)
        need(key not in result, key)
        result[key] = row
    return result


def usd(x):
    v = Decimal(x.numerator) / Decimal(x.denominator)
    need(F(v) == x, "неточное представление суммы")
    return format(v, "f")


def save(name, rows, write):
    dest = HERE / (name + ".csv")
    stream = io.StringIO()
    table = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
    table.writeheader()
    table.writerows(rows)
    data = stream.getvalue().encode()
    if write:
        dest.write_bytes(data)
    need(dest.read_bytes() == data, name)
    print(dest.name, len(rows), hashlib.sha256(data).hexdigest())


def headroom(nav, values, issue):
    total = sum(values.values())
    if issue == ALL:
        return PORT * nav - total, (1 - PORT) * total
    value = values[issue]
    return NAME * nav - value, NAME * total + (1 - 2 * NAME) * value


def radius(slack, sensitivity):
    if slack < 0:
        return None
    return min(F(1), slack / sensitivity) if sensitivity else F(1)


def record(result, size, issue):
    result.update(
        status="ALREADY_OVER" if size is None else "SAFE_THROUGH",
        radius=size,
        tightest=issue,
        radius_bp=None if size is None else f"{float(10000 * size):.6f}",
    )
    for bp in (1, 10, 100):
        result[f"safe_{bp}bp"] = int(size is not None and size >= F(bp, 10000))
    return result


def worst_start(items):
    # При нарушении показываем худший запас, при допустимости - ближайший порог
    violations = [(s, k) for k, s, r in items if s < 0]
    if violations:
        return None, min(violations)[1]
    return min((r, k) for k, s, r in items)


def fixed_orders(packets):
    stages = index(read(A25 + "stages.csv"), "model", "signal", "stage")
    issues = index(read(A25 + "issues.csv"), "model", "signal", "security_id")
    orders = index(read(A25 + "orders.csv"), "model", "signal", "security_id")
    flows = index(read(A25 + "decomposition.csv"), "model", "signal")
    claims = defaultdict(F)
    for r in read(A25 + "cash_events.csv"):
        if r["type"] == "dividend_entitlement":
            need(F(r["amount_usd"]) == F(r["units_before_ex"]) * F(r["usd_per_share"]), "право")
            claims[r["model"], r["signal"]] += F(r["amount_usd"])
    need((len(stages), len(issues), len(orders), len(flows)) == (216, 666, 465, 36), "входы A25")
    overview, detail = [], []
    filled = 0
    for key, flow in sorted(flows.items()):
        group = packets[key + ("archive",)]
        start, trade, close = [stages[key + (name,)] for name in ("start", "trade_price_fee", "close")]
        for layer in (start, trade, close):
            need(layer["status"] == "exact" and layer["execution"] == flow["execution"], "неполный слой")
        nav = F(start["nav_usd"])
        stocks, marked, after = {}, {}, {}
        drift = F(0)
        for k, r in group.items():
            row = issues.pop(key + (k,))
            h, p, d = int(r["held"]), F(r["mark"]), int(r["sent"])
            need(h == int(row["held_at_signal"]) and p == F(row["signal_mark_usd"]), k)
            q = 0
            if d:
                o = orders.pop(key + (k,))
                q = int(o["archived_fill"])
                need(
                    int(o["signed_order"]) == d
                    and q in (0, d)
                    and p == F(o["signal_mark_usd"])
                    and F(o["order_limit_usd"]) == F(r["limit"])
                    and int(o["held_at_signal"]) == h
                    and o["execution"] == flow["execution"],
                    k,
                )
                if q:
                    a = F(o["fill_price_usd"])
                    need(q * (a - F(r["limit"])) <= 0 and F(o["commission_usd"]) == abs(q) * a * FEE, k)
                    nav -= q * (a - p) + abs(q) * a * FEE
                    filled += 1
                else:
                    need(F(o["commission_usd"]) == 0, "комиссия при отказе")
            n = h + q
            need(
                q == int(row["archived_fill"])
                and n == int(row["units_fixed_quantities"]) == int(row["verified_close_units"])
                and n >= 0,
                k,
            )
            stocks[k], marked[k] = h * p, n * p
            after[k] = n * F(row["close_mark_usd"]) if n else F(0)
            if n:
                drift = max(drift, abs(after[k] / marked[k] - 1))
            need(NAME * F(close["nav_usd"]) - after[k] == F(row["close_10pct_slack_usd"]), k)
        claim = claims[key]
        base = nav + claim
        cash = base - sum(marked.values())
        final = cash + sum(after.values())
        need(
            claim == F(flow["new_claim_usd"]) and cash > 0 and final == F(flow["archive_close_nav_usd"]), key
        )
        for row, v, amounts in (
            (start, F(start["nav_usd"]), stocks),
            (trade, nav, marked),
            (close, final, after),
        ):
            need(
                v == F(row["nav_usd"])
                and sum(amounts.values()) == F(row["stocks_usd"])
                and PORT * v - sum(amounts.values()) == F(row["risk_slack_usd"])
                and NAME * v - max(amounts.values()) == F(row["name_slack_usd"]),
                key,
            )
        old, margins, cross = [], [], []
        for k in [ALL, *sorted(group)]:
            s0, b = headroom(nav, marked, k)
            s, _ = headroom(base, marked, k)
            end, _ = headroom(final, after, k)
            t = s / (s - end) if s >= 0 and end < 0 else None
            if t is not None:
                need(0 <= t < 1 and (1 - t) * s + t * end == 0, k)
                cross.append((t, k))
            if s >= 0 and end < 0:
                need(s < drift * b, "радиус не согласуется с закрытием")
            old.append((k, s0, radius(s0, b)))
            margins.append((k, s, radius(s, b)))
            single = (1 - NAME) * marked[k] if k != ALL else None
            common = abs(NAME * sum(marked.values()) - marked[k]) if k != ALL else b
            detail.append(
                {
                    "model": key[0],
                    "signal": key[1],
                    "constraint": k,
                    "pre_claim_slack": usd(s0),
                    "base_slack": usd(s),
                    "sensitivity": usd(b),
                    "close_slack": usd(end),
                    "safe_radius": radius(s, b),
                    "single_radius": radius(s, single) if single else None,
                    "common_radius": radius(s, common),
                    "cross_fraction": t,
                }
            )
        before, _ = worst_start(old)
        size, issue = worst_start(margins)
        first = min(cross) if size is not None and cross else (None, None)
        initial = min(F(start["risk_slack_usd"]), F(start["name_slack_usd"]))
        end = min(F(close["risk_slack_usd"]), F(close["name_slack_usd"]))
        overview.append(
            record(
                {
                    "model": key[0],
                    "signal": key[1],
                    "execution": flow["execution"],
                    "start_ok": int(initial >= 0),
                    "pre_claim_radius": before,
                    "new_claim": usd(claim),
                    "close_ok": int(end >= 0),
                    "max_move": drift,
                    "first_cross": first[0],
                    "first_issue": first[1],
                },
                size,
                issue,
            )
        )
    need(filled == 442 and not orders and not issues, "неполная связь A25")
    return overview, detail


def envelope(nav, held, price, qty, deal, target):
    # Для каждой заявки два конца. Сначала минимизируем по ценам при заданном количестве
    cap = PORT if target == ALL else NAME
    start, slope = cap * nav, F(0)
    terms = {}
    cuts = {F(0), F(1)}
    for k, h in held.items():
        w = int(target == ALL or target == k)
        p, d, a = price[k], qty[k], deal[k]
        need(h >= 0 and h + d >= 0 and p > 0 and a > 0, k)
        start -= w * h * p
        slope += abs(cap - w) * h * p
        if d:
            effect = -cap * (d * (a - p) + abs(d) * a * FEE) - w * d * p
            exposure = abs(cap - w) * d * p
            terms[k] = effect, exposure
            switch = effect / exposure
            if 0 < switch < 1:
                cuts.add(switch)

    def at(r):
        return start - r * slope + sum(min(0, x - r * y) for x, y in terms.values())

    zero = at(0)
    if zero < 0:
        return zero, None, []
    left, before, bound = F(0), zero, F(1)
    for right in sorted(cuts)[1:]:
        value = at(right)
        need(value <= before, "нарушена монотонность")
        if value < 0:
            bound = left + (right - left) * before / (before - value)
            break
        left, before = right, value
    # В точке равенства выбираем сторону, определяющую наклон справа
    chosen = sorted(k for k, (x, y) in terms.items() if x - bound * y < 0 or (x == bound * y and y > 0))
    paid = {k: qty[k] if k in chosen else 0 for k in held}
    money = nav - sum(held[k] * price[k] + d * deal[k] + FEE * abs(d) * deal[k] for k, d in paid.items())
    amounts = {k: (h + paid[k]) * price[k] for k, h in held.items()}
    s, b = headroom(money + sum(amounts.values()), amounts, target)
    need(money > 0 and at(bound) == s - bound * b and at(bound) >= 0, target)
    need(bound == 1 or (at(bound) == 0 and b > 0), "граница не достигнута")
    return zero, bound, chosen


def joint(packets):
    initial = index(
        [r for r in read(HQ + "limits.csv") if r["scenario"] == "start"], "model", "signal", "rule"
    )
    rows = [r for r in read(N4 + "frontiers.csv") if r["criterion"] == "strict"]
    need(
        len(index(rows, "model", "signal", "rule", "prices")) == 96 and len(packets) == len(initial) == 48,
        "N4",
    )
    results = []
    for r in rows:
        key = r["model"], r["signal"], r["rule"]
        mode = r["prices"]
        info = {
            "model": key[0],
            "signal": key[1],
            "rule": key[2],
            "prices": mode,
            "n4_status": r["status"],
            "alpha": r["last_package_left"],
            "filled_ids": None,
        }
        if r["status"].startswith("STOP"):
            need(not info["alpha"], "пакет после STOP")
            item = record(info, None, None)
            item["status"] = "N4_STOP"
            results.append(item)
            continue
        need(r["status"] in ("FULL", "REDUCED") and mode in ("limit", "mark"), "статус N4")
        nav, cash = F(initial[key]["nav_usd"]), F(initial[key]["cash_usd"])
        alpha = F(info["alpha"])
        h, p, d, a = {}, {}, {}, {}
        for k, row in packets[key].items():
            h[k], p[k] = int(row["held"]), F(row["mark"])
            q = int(row["sent"])
            d[k] = floor(alpha * q) if q > 0 else q
            a[k] = F(row["limit"]) if mode == "limit" and q else p[k]
        need(cash - sum(max(0, d[k]) * a[k] * (1 + FEE) for k in h) == F(r["cash_min_usd"]) >= 0, "касса N4")
        need(nav - sum(h[k] * p[k] + max(0, d[k]) * a[k] * (1 + FEE) for k in h) > 0, "денежная часть")
        limits = {k: envelope(nav, h, p, d, a, k) for k in [ALL, *sorted(h)]}
        need(
            limits[ALL][0] == F(r["risky_slack_usd"]) >= 0
            and min(limits[k][0] for k in h) == F(r["name_slack_usd"]) >= 0,
            "сверка N4",
        )
        size, issue = min((entry[1], k) for k, entry in limits.items())
        info["filled_ids"] = "|".join(limits[issue][2])
        results.append(record(info, size, issue))
    need(sum(i["status"] == "SAFE_THROUGH" for i in results) == 33, "допустимые N4")
    return results


def controls():
    # Небольшой полный перебор с внутренними количествами и разными направлениями движения
    h = {"X": 1, "Y": 2, "Z": 0}
    p = {"X": F(8), "Y": F(4), "Z": F(2)}
    q = {"X": -1, "Y": -2, "Z": 4}
    a = {"X": F("7.61"), "Y": F("3.92"), "Z": F("2.09")}
    for target in [ALL, *h]:
        s0, limit, _ = envelope(F(84), h, p, q, a, target)
        values = []
        for u in product(*[range(abs(d) + 1) for d in q.values()]):
            qty = {k: x if q[k] > 0 else -x for k, x in zip(h, u)}
            nav = 84 - sum(d * (a[k] - p[k]) + FEE * abs(d) * a[k] for k, d in qty.items())
            holdings = {k: p[k] * (h[k] + qty[k]) for k in h}
            s, b = headroom(nav, holdings, target)
            values.append((s, radius(s, b)))
        need(s0 == min(x[0] for x in values) and limit == min(x[1] for x in values), "перебор")
    need(radius(F(0), F(1)) == 0 and radius(F(-1), F(1)) is None and radius(F(1), F(0)) == 1, "край")
    need(envelope(F(79), h, p, q, a, "X")[1] is None, "исходное превышение")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    controls()
    packets = defaultdict(dict)
    for r in read(HQ + "packets.csv"):
        block = packets[r["model"], r["signal"], r["rule"]]
        need(r["security_id"] not in block, "повтор бумаги")
        block[r["security_id"]] = r
    overview, detail = fixed_orders(packets)
    robust = joint(packets)
    for name, rows in [("close", overview), ("constraints", detail), ("joint", robust)]:
        save(name, rows, args.write)
    print(
        "Старт, до переоценки, закрытие",
        Counter((r["start_ok"], r["status"], r["close_ok"]) for r in overview),
    )
