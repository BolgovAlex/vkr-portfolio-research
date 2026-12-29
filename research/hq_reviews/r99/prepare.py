"""R99. Условные ограничения глубины на двух сторонах сохраненных сделок"""

import csv
import hashlib
import shutil
import sys
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

R = Path(__file__).resolve().parent
BASE = R.parent / "r98" / "shared"
YEARS = (2019, 2020, 2021)
MODELS = "HBM"
COUNT = {"days": 2280, "packets": 108, "orders": 1412, "years": 9}


def need(ok, *args):
    if not ok:
        raise ValueError(args)


def ceildiv(n, d):
    return -(-n // d)


class Order(NamedTuple):
    pos: int
    qty: int
    price: int
    limit: int

    @property
    def step(self):
        return ceildiv(self.price, 10_000)

    def minimum(self):
        """Первая глубина с допустимой ценой последней акции"""
        gap = self.limit - self.price if self.qty > 0 else self.price - self.limit
        need(gap >= 0 and min(self.price, self.limit) > 0 and self.qty != 0, self)
        levels = 1 + gap // self.step
        return ceildiv(ceildiv(abs(self.qty), levels) * self.price, 100)

    def expense(self, depth):
        """Расход в миллионных USD, только на стороне допустимой цены"""
        k = 100 * depth // self.price
        need(k > 0, self, depth)
        a, r = divmod(abs(self.qty), k)
        return self.step * (k * a * (a - 1) // 2 + a * r) * (10003 if self.qty > 0 else 9997)


class State(NamedTuple):
    depth: int
    prior: tuple
    totals: tuple


def stairs(orders):
    """Только скачки расходов. Одновременные изменения обрабатываем вместе"""
    lower = max((o.minimum() for o in orders), default=0)
    by_depth = defaultdict(lambda: defaultdict(int))
    by_depth[lower]
    for o in orders:
        old = o.expense(lower)
        by_depth[lower][o.pos] += old
        for shares in range(100 * lower // o.price + 1, abs(o.qty) + 1):
            depth = ceildiv(shares * o.price, 100)
            val = o.expense(depth)
            if val != old:
                by_depth[depth][o.pos] += val - old
                old = val
    cost = [0] * 36
    states = []
    for depth, delta in sorted(by_depth.items()):
        for slot, inc in delta.items():
            cost[slot] += inc
        prior, totals = [], []
        for i in range(0, 36, 12):
            total = 0
            for extra in cost[i : i + 12]:
                prior.append(total)
                total += extra
            totals.append(total)
        states.append(State(depth, tuple(prior), tuple(totals)))
    need(not any(states[-1].totals), "full")
    return states


def allows(buy, sell, rooms):
    return all(r is None or x + y <= r for x, y, r in zip(buy.prior, sell.prior, rooms, strict=True))


def border(buys, sells, rooms, u):
    """От больших y к малым. Верхний угол уже покрывает каждую заявку по C"""
    unknown = None in rooms
    rows = []

    def add(lo, hi, status, y):
        if lo > hi:
            return
        if rows and rows[-1][2:] == (status, y):
            rows[-1] = (rows[-1][0], hi, status, y)
        else:
            rows.append((lo, hi, status, y))

    add(0, buys[0].depth - 1, "FAIL", None)
    j = len(sells)
    for i, b in enumerate(buys):
        while j > 0 and allows(b, sells[j - 1], rooms):
            j -= 1
        hi = buys[i + 1].depth - 1 if i + 1 < len(buys) else u
        if j == len(sells):
            add(b.depth, hi, "FAIL", None)
        elif unknown:
            add(b.depth, hi, "UNKNOWN", None)
        else:
            add(b.depth, hi, "PASS", sells[j].depth)
    return rows


def cases(front, u):
    points = {"D" + str(d): (d, d) for d in (100, 500, 1000, 2500, 5000)}
    points["FULL"] = (u, u)
    pairs = [(x, y) for x, _, s, y in front if s == "PASS"]
    if pairs:
        eq = min(max(x, y) for x, y in pairs)
        need(eq > 0, "equal", eq)
        points.update(EQUAL=(eq, eq), BELOW=(eq - 1, eq - 1), LEFT=pairs[0], BOTTOM=pairs[-1])
    return points


def costs(schedule, initial):
    """С первой глубины из общей области, включая начало постоянного участка"""
    for i, state in enumerate(schedule):
        if i + 1 < len(schedule) and schedule[i + 1].depth <= initial:
            continue
        yield max(state.depth, initial), *state.totals


def group(rows, packets):
    price_by_key = {}
    seen = set()
    reserve = [0] * 36
    cash = [None] * 36
    positions = {}
    for p in packets:
        key = (p["model"], p["signal"])
        slot = 12 * MODELS.index(key[0]) + int(p["month"]) - 1
        need(key not in positions and 0 <= slot < 36 and p["prior_status"] in {"PASS", "UNKNOWN"}, key)
        positions[key] = (slot, p["execution"])
        reserve[slot] = int(p["reserve_micro"])
        if p["prior_status"] == "PASS":
            cash[slot] = int(p["cash_micro"]) - reserve[slot]
    need({v[0] for v in positions.values()} == set(range(36)), "signals")
    active = []
    for r in rows:
        key = (r["model"], r["signal"])
        ticket = key + (r["security_id"],)
        i, day = positions[key]
        need(ticket not in seen and day == r["execution"] and int(r["month"]) == i % 12 + 1, ticket)
        seen.add(ticket)
        q, lim = int(r["submitted"]), int(r["limit_cents"])
        need(q != 0 and lim > 0, ticket)
        if q > 0:
            reserve[i] -= q * lim * 10003
        if r["status"] == "UNKNOWN":
            need(not r["filled"] and not r["price_cents"], ticket, "unknown")
            continue
        need(r["status"] == "RECORDED" and int(r["filled"]) == q, ticket)
        c = int(r["price_cents"])
        ref = (day, r["security_id"])
        need(c > 0 and price_by_key.setdefault(ref, c) == c, ref, "base price")
        active.append(Order(i, q, c, lim))
    need(not any(reserve), "reserve")
    return active, cash


def table(out, name, columns, rows):
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns.split())
        writer.writerows(rows)


def main(out):
    data = {}
    expected = dict(line.split("  ", 1)[::-1] for line in (R / "inputs.sha256").read_text().splitlines())
    for name, count in COUNT.items():
        path = BASE / (name + ".csv")
        key = str(path.relative_to(R.parents[2]))
        need(hashlib.sha256(path.read_bytes()).hexdigest() == expected[key], name)
        with path.open(encoding="utf-8", newline="") as stream:
            data[name] = list(csv.DictReader(stream))
        need(len(data[name]) == count, name)
    records = {
        year: group(*([r for r in data[n] if int(r["year"]) == year] for n in ("orders", "packets")))
        for year in YEARS
    }
    full = [o for orders, _ in records.values() for o in orders]
    need(len(full) == 1387, "coverage")
    u = max(10_000, max(ceildiv(o.price * abs(o.qty), 100) for o in full))
    fronts, charges, points = [], [], []
    for year, (orders, rooms) in records.items():
        buys = stairs([o for o in orders if o.qty > 0])
        sells = stairs([o for o in orders if o.qty < 0])
        front = border(buys, sells, rooms, u)
        fronts.extend((year, u, *r) for r in front)
        controls = cases(front, u)
        points.extend((year, name, *pair) for name, pair in controls.items())
        if "EQUAL" in controls:
            for tag, schedule, first in (
                ("BUY", buys, controls["LEFT"][0]),
                ("SELL", sells, controls["BOTTOM"][1]),
            ):
                charges.extend((year, tag, *r) for r in costs(schedule, first))
        print(
            year, "u", u, "intervals", len(front), "points", len(controls), "equal", controls.get("EQUAL")
        )
    out.mkdir()
    for name in COUNT:
        shutil.copyfile(BASE / (name + ".csv"), out / (name + ".csv"))
    table(out, "frontier", "year u x_lo x_hi status y_min", fronts)
    table(out, "costs", "year side depth h_micro b_micro m_micro", charges)
    table(out, "points", "year case x y", points)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
