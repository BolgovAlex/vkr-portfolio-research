"""Independent exact check of the R24 Sol 1 first answer (stdlib, read-only)."""

import csv
import json
import sys
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from collections import defaultdict
from fractions import Fraction as F
from hashlib import sha256
from itertools import product
from math import lcm
from pathlib import Path
from unittest.mock import patch


MODELS = "HBM"
PAIRS = ("B-H", "H-M", "B-M")
MODES = ("FULL_CAP", "FREE_CAP")
RADII = ("0", "1", "10", "100", "LIMIT")
DATES = {"2020-01-02": "2019-12-31", "2020-02-03": "2020-01-31"}
RATE = F(3, 10_000)
PACKET = ("model", "signal", "execution")
POOL = ("execution", "security_id", "side")
CONTROL = POOL + ("model", "radius", "mode")
LOCAL = POOL + ("pair", "radius", "mode")
WITNESS = LOCAL + ("edge", "model")
FILL = ("qty", "filled", "walk_usd", "gross_usd", "fee_usd")
MANIFEST = "72d6bd1e06137c0999fea37f64714edde7b5ba0fb5fd6cd8989344e31bfc1ad0"


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def read(path, columns):
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file, strict=True)
        rows = {}
        for row in reader:
            key = tuple(row[col] for col in columns)
            require(all(key) and key not in rows and None not in row and None not in row.values(),
                    (path.name, key))
            rows[key] = row
    return rows


def compare(row, key, values):
    for col, value in values.items():
        require(row[col] == str(value), (key, col, row[col], str(value)))


def bound(quantities, nav, pair, close, width, direction, mode):
    x, y = pair.split("-")
    n = max(quantities.values())
    coefficients = (RATE * close / nav[y], -RATE * close / nav[x],
                    width * (1 + direction * RATE) / nav[y],
                    -width * (1 + direction * RATE) / nav[x])
    unit = lcm(*(value.denominator for value in coefficients))
    a, b, c, d = (int(value * unit) for value in coefficients)
    low = high = None
    scan = range(n + 1) if mode == "FREE_CAP" else (n,)
    for k in scan:
        qx, qy = min(k, quantities[x]), min(k, quantities[y])
        base = a * qy + b * qx
        for t in (0, min(qx, qy), max(qx, qy), k):
            value = base + c * max(qy - t, 0) + d * max(qx - t, 0)
            if low is None or (value, k, -t) < low:
                low = value, k, -t
            if high is None or (-value, k, -t) < high:
                high = -value, k, -t
    lo, lk, lt = low
    hi, hk, ht = high
    return ((F(10_000 * lo, unit), lk, -lt), (F(-10_000 * hi, unit), hk, -ht)), len(scan)


def fill(qty, prices, close, direction):
    got = prices[:qty]
    gross = sum(got, F(0))
    return dict(zip(FILL, (qty, len(got), direction * sum((p - close for p in got), F(0)),
                           gross, gross * RATE), strict=True))


def prices(k, t, close, tail, width, direction):
    require(0 <= t <= k and direction * (tail - close) == width and min(close, tail) > 0,
            ("step", k, t, close, tail))
    return (close,) * t + (tail,) * (k - t)


def ledgers(order, position, account, zero):
    require(len(order) == 67 and len(position) == 106 and len(account) == len(zero) == 6, "input count")
    require(set(account) == set(zero) == {(m, s, e) for m in MODELS for e, s in DATES.items()}, "packets")
    for execution, n in zip(DATES, (30, 37), strict=True):
        require(sum(k[2] == execution for k in order) == n, (execution, "order count"))
    for execution, n in zip(DATES, (48, 58), strict=True):
        require(sum(k[2] == execution for k in position) == n, (execution, "position count"))

    pools = {}
    archived_navs = {}
    navs = defaultdict(dict)
    for (model, signal, execution), row in account.items():
        packet = model, signal, execution
        start, payment, rights, nav = (F(row[k]) for k in (
            "signal_cash_usd", "payment_after_trades_usd", "closing_rights_usd", "signal_nav_usd"))
        navs[execution][model] = nav
        close_position = {}
        signal_equity = F(0)
        for key, pos in position.items():
            if key[:3] == packet:
                sid = key[3]
                qty = int(pos["held"])
                close = F(pos["close_usd"])
                mark = F(pos["signal_mark_usd"])
                require(qty >= 0 and close > 0 and (mark > 0 or qty == mark == 0), key)
                close_position[sid] = [qty, close]
                signal_equity += qty * mark
        reserve = spent = pending = fees = F(0)
        count = 0
        for key, trade in order.items():
            if key[:3] != packet:
                continue
            sid = key[3]
            side = key[4]
            qty, close, limit = int(trade["qty"]), F(trade["close_usd"]), F(trade["limit_usd"])
            direction = {"BUY": 1, "SELL": -1}[side]
            require(sid in close_position and close_position[sid] == [int(trade["held"]), close], key)
            require(qty > 0 and close > 0 and limit > 0 and direction * (limit - close) >= 0, key)
            pool_key = execution, sid, side
            old_close, old_limit, amounts = pools.setdefault(pool_key, (close, limit, dict.fromkeys(MODELS, 0)))
            require((close, limit) == (old_close, old_limit) and amounts[model] == 0, key)
            amounts[model] = qty
            close_position[sid][0] += direction * qty
            require(close_position[sid][0] >= 0, key)
            gross, fee = qty * close, qty * close * RATE
            require(F(trade["archive_fee_usd"]) == fee, (key, "order fee"))
            fees += fee
            count += 1
            if direction == 1:
                reserve += qty * limit + qty * limit * RATE
                spent += gross + fee
            else:
                pending += gross - fee
        cash = start + payment - spent
        equity = sum((qty * close for qty, close in close_position.values()), F(0))
        result = cash + pending + equity + rights
        require(0 <= spent <= reserve <= start and nav > 0 and nav >= start + signal_equity, packet)
        compare(row, packet, dict(orders=count, archive_cash_usd=cash, archive_pending_usd=pending,
                                  archive_equity_usd=equity, archive_fee_usd=fees, archive_nav_usd=result,
                                  reserved_usd=reserve))
        compare(zero[packet], packet, dict(
            orders=count, signal_nav_usd=nav, signal_cash_usd=start, signal_equity_usd=signal_equity,
            implied_signal_rights_usd=nav-start-signal_equity, reserved_usd=reserve, spent_usd=spent,
            payment_after_trades_usd=payment, closing_rights_usd=rights, computed_cash_usd=cash,
            computed_pending_usd=pending, computed_equity_usd=equity, computed_fee_usd=fees,
            computed_nav_usd=result, archive_nav_usd=result))
        archived_navs[packet] = result
    require(all(key[:3] in account for key in (*order, *position)) and len(pools) == 32, "input coverage")
    return pools, navs, archived_navs


def main(source, outcome, role):
    raw = (role / "manifest.json").read_bytes()
    require(sha256(raw).hexdigest() == MANIFEST, "frozen manifest")
    manifest = json.loads(raw)
    for name, digest in manifest["input_sha256"].items():
        require(sha256((source / name).read_bytes()).hexdigest() == digest, name)

    order = read(source / "orders.csv", PACKET + ("security_id", "side"))
    position = read(source / "positions.csv", PACKET + ("security_id",))
    account = read(source / "accounts.csv", PACKET)
    zero = read(outcome / "zero_control.csv", PACKET)
    pools, navs, archived_navs = ledgers(order, position, account, zero)
    for packet, nav in sorted(archived_navs.items()):
        print("PASS archive NAV", *packet, nav)

    controls = read(outcome / "controls.csv", CONTROL)
    local = read(outcome / "local.csv", LOCAL)
    witness = read(outcome / "witness_fills.csv", WITNESS)
    require(not read(outcome / "stops.csv", ("signal", "key", "status")), "nominal STOP")
    expected = {key: set() for key in ("control", "local", "witness")}
    scans = zero_rows = sells = zero_fills = 0
    tampered = None

    for key, (close, limit, amounts) in sorted(pools.items()):
        e, _, side = key
        direction = 1 if side == "BUY" else -1
        nav = navs[e]
        n = max(amounts.values())
        for radius, mode in product(RADII, MODES):
            gap = direction * (limit - close)
            width = gap if radius == "LIMIT" else min(gap, close * F(int(radius), 10_000))
            tail = close + direction * width
            capacity = n if mode == "FULL_CAP" else n // 2
            scenario = prices(capacity, capacity // 2, close, tail, width, direction)
            for model, qty in amounts.items():
                if qty:
                    lookup = (*key, model, radius, mode)
                    expected["control"].add(lookup)
                    compare(controls[lookup], lookup, {"capacity": capacity, **fill(qty, scenario, close, direction)})
            for pair in PAIRS:
                context = (*key, pair, radius, mode)
                expected["local"].add(context)
                row = local[context]
                compare(row, context, dict(qty_h=amounts["H"], qty_b=amounts["B"], qty_m=amounts["M"],
                                           max_qty=n, close_usd=close, limit_usd=limit, u_usd=width))
                edges, scan = bound(amounts, nav, pair, close, width, direction, mode)
                scans += scan
                x, y = pair.split("-")
                if not amounts[x] and not amounts[y]:
                    zero_rows += 1
                    require(edges[0][0] == edges[1][0] == 0, context)
                for edge, (value, k, t) in zip(("lower", "upper"), edges, strict=True):
                    compare(row, context, {f"{edge}_bp": value, f"{edge}_k": k,
                                            f"{edge}_at_close": t, f"{edge}_tail_usd": tail})
                    scenario = prices(int(row[f"{edge}_k"]), int(row[f"{edge}_at_close"]),
                                      close, F(row[f"{edge}_tail_usd"]), width, direction)
                    retained = {}
                    for model, qty in sorted(amounts.items()):
                        lookup = (*context, edge, model)
                        expected["witness"].add(lookup)
                        execution = fill(qty, scenario, close, direction)
                        compare(witness[lookup], lookup, {"signal_nav_usd": nav[model], **execution})
                        retained[model] = (execution["walk_usd"] + execution["fee_usd"]) / nav[model]
                        if direction < 0 and execution["walk_usd"] > 0:
                            require(execution["fee_usd"] < RATE * close * execution["filled"], lookup)
                            sells += 1
                        if execution["filled"] == 0:
                            require(all(not execution[field] for field in FILL[2:]), lookup)
                            zero_fills += 1
                    require(10_000 * (retained[y] - retained[x]) == value, context)
                    if tampered is None and width > 0 and amounts[x] != amounts[y] and k > 0:
                        other_t = k if t != k else 0
                        alternate = prices(k, other_t, close, tail, width, direction)
                        other_x, other_y = (fill(amounts[m], alternate, close, direction) for m in (x, y))
                        alternate_value = 10_000 * (
                            (other_y["walk_usd"] + other_y["fee_usd"]) / nav[y]
                            - (other_x["walk_usd"] + other_x["fee_usd"]) / nav[x])
                        if alternate_value != value:
                            changed = {**row, f"{edge}_at_close": str(other_t),
                                       f"{edge}_bp": str(alternate_value)}
                            try:
                                compare(changed, context, {f"{edge}_bp": value, f"{edge}_at_close": t})
                            except AssertionError:
                                tampered = "/".join((*context, edge)), t, other_t, value, alternate_value
                            else:
                                raise AssertionError("independent oracle accepted a nonextremal step")
                if mode == "FREE_CAP":
                    full = local[(*key, pair, radius, "FULL_CAP")]
                    require(edges[0][0] <= min(F(0), F(full["lower_bp"]))
                            <= max(F(0), F(full["upper_bp"])) <= edges[1][0], context)
    for label, rows, count in (("control", controls, 670), ("local", local, 960), ("witness", witness, 5760)):
        require(set(rows) == expected[label] and len(rows) == count, label)
    require(list(controls) == sorted(controls), "control key order")
    require(tampered is not None, "no substantive mutation")
    print("PASS rejected consistent changed step", *tampered)
    print("PASS 3 input hashes, 32 keys, 670 controls, 960 local bounds (1920 edges and ties), "
          "5760 witnesses, 6 archived NAVs, 0 STOP")
    print("PASS integer K evaluations", scans, "both quantities zero", zero_rows,
          "zero witness fills", zero_fills, "sell walked fills", sells)

    buy = dict(H=1, B=2, M=0)
    nav = dict.fromkeys(MODELS, F(10_000))
    edges, _ = bound(buy, nav, "B-H", F(100), F(1), 1, "FULL_CAP")
    x = fill(2, (F(100), F(100)), F(100), 1)
    y = fill(1, (F(101), F(101)), F(100), 1)
    split = y["walk_usd"] + y["fee_usd"] - x["walk_usd"] - x["fee_usd"]
    require(edges[0][0] == F("-1.0303") and edges[1][0] == F("-0.03") and split == F("0.9703"), "split")
    print("PASS split prices outside common interval", edges[0][0], edges[1][0], split)


class PersistentText(StringIO):
    def close(self):
        pass


class MemoryPath:
    def __init__(self, content, key=None):
        self.content = content
        self.key = key

    def __truediv__(self, key):
        return MemoryPath(self.content, key)

    def mkdir(self):
        require(not self.content, "new output location")

    def open(self, mode="r", **kwargs):
        if mode == "x":
            require(self.key not in self.content, self.key)
            self.content[self.key] = PersistentText(newline="")
        stream = self.content[self.key]
        return stream if mode == "x" else StringIO(stream.getvalue(), newline="")

    def read_bytes(self):
        return self.content[self.key].getvalue().encode()

    def write_text(self, text, **kwargs):
        self.content[self.key] = StringIO(text, newline="")


def cli_checks(source, outcome, role):
    # The independent oracle above never imports or calls the implementation.
    sys.path.insert(0, str(role))
    import run

    def cli(in_path):
        target = MemoryPath({})
        args = ["run.py", "IN", "OUT"]
        with patch.object(run, "Path", side_effect={"IN": in_path, "OUT": target}.get), \
                patch.object(sys, "argv", args), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            code = run.main()
        return code, target

    code, nominal = cli(source)
    require(code == 0, "CLI status")
    names = ("controls.csv", "local.csv", "witness_fills.csv", "zero_control.csv", "stops.csv", "report.json")
    for name in names:
        require((nominal / name).read_bytes() == (outcome / name).read_bytes(), ("repeat", name))
    print("PASS candidate CLI with in-memory output, 6 byte-identical files")

    for action in ("bad signal", "missing order"):
        memory = {}
        for name in ("orders.csv", "positions.csv", "accounts.csv"):
            memory[name] = StringIO((source / name).read_bytes().decode(), newline="")
        rows = list(csv.reader(memory["orders.csv"]))
        i = rows[0].index("signal")
        j = next(index for index, row in enumerate(rows[1:], 1) if row[i] == "2019-12-31")
        if action == "bad signal":
            rows[j][i] = "2019-12-30"
            expect = f"orders.csv:{j + 1}"
        else:
            del rows[j]
            expect = "orders.csv/2019-12-31"
        stream = StringIO(newline="")
        csv.writer(stream, lineterminator="\n").writerows(rows)
        memory["orders.csv"] = stream
        code, changed = cli(MemoryPath(memory))
        with (changed / "stops.csv").open() as stream:
            stops = [(row["signal"], row["key"]) for row in csv.DictReader(stream)]
        report = json.loads((changed / "report.json").read_bytes())
        require(code == 1 and stops == [("2019-12-31", expect)] and report["status"] == "STOP"
                and report["sessions"]["2020-01-31"]["status"] == "PASS", (action, stops))
        counts = []
        for name in names[:4]:
            with (changed / name).open() as stream:
                observed = list(csv.DictReader(stream))
            with (nominal / name).open() as stream:
                independent = [row for row in csv.DictReader(stream) if row["execution"] == "2020-02-03"]
            require(observed == independent, (action, name))
            counts.append(len(observed))
        print("PASS", action, "STOP", *stops[0], "independent date PASS", *counts)


if __name__ == "__main__":
    paths = tuple(Path(value) for value in sys.argv[1:])
    main(*paths)
    cli_checks(*paths)
