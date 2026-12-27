"""Общие входы и условия модельного продолжения США в 2020 году"""
import csv
import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
MANIFEST = "ec22ba6bceea9f9174d11afbb9eb6addb9dae6d2272aaf5738a65ca1e0994862"
SIGNAL = "2020-02-28"
OPEN = "2020-03-02"
END = "2020-03-31"
MODELS = "HBM"
FE = "CUSIP.337932107"
FEE = 3


class Stop(ValueError):
    pass


def require(condition, *details):
    if not condition:
        raise Stop(" ".join(map(str, details)))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        names = reader.fieldnames or []
        require(names and len(set(names)) == len(names), path.name, "HEADER")
        rows = list(reader)
        require(all(None not in row and None not in row.values() for row in rows), path.name, "WIDTH")
        return rows


def pins(*groups):
    path = HERE / "inputs/manifest.csv"
    require(digest(path) == MANIFEST, "MANIFEST")
    inputs = read(path)
    require(set(groups) <= {r["group"] for r in inputs}, "GROUP")
    for row in inputs:
        if not groups or row["group"] in groups:
            f = ROOT / row["path"]
            require(f.is_file() and not f.is_symlink() and digest(f) == row["sha256"], "PIN", row["path"])


def index(rows, *cols):
    result = {}
    for row in rows:
        key = tuple(row[c] for c in cols)
        require(all(key) and key not in result, "DUPLICATE_OR_EMPTY", key)
        result[key] = row
    return result


def units(value, scale=1_000_000):
    v = Decimal(value) * scale
    require(v.is_finite() and v == int(v), "PRECISION", value)
    return int(v)


def iso(day):
    require(date.fromisoformat(day).isoformat() == day, "DATE", day)
    return day


def calendar():
    first = HQ / "r25/inputs"
    windows = read(first / "windows.csv")
    sessions = read(first / "sessions.csv")
    universe = read(first / "universe.csv")
    require((len(windows), len(sessions), len(universe)) == (12, 252, 490), "CALENDAR")
    days = [iso(r["date"]) for r in sessions]
    require(days == sorted(set(days)) and days[-1] == "2020-12-30", "DAYS")
    machines = index(universe, "signal", "security_id")
    signal = "2019-12-31"
    grid = {}
    for row in windows:
        require(row["signal"] == signal, "LINK", signal)
        dates = [s["date"] for s in sessions if s["signal"] == signal]
        ids = sorted(i for k, i in machines if k == signal)
        require(len(dates) == int(row["sessions"]) and signal < dates[0] == row["execution"]
                and dates[-1] == row["end"] and len(ids) == int(row["known"]), signal, "WINDOW")
        require(sum(int(machines[signal, i]["active"]) for i in ids) == int(row["active"]) == 16,
                signal, "ACTIVE")
        grid[signal] = (dates, ids)
        signal = dates[-1]
    require(sum(len(dates) * len(ids) for dates, ids in grid.values()) == 10319, "GRID")
    return grid


def initial():
    """Подтвердить состояние до обращения к ценам второго марта"""
    gate = HQ / "r45/results"
    packets = index(read(gate / "sol_1/output/packets.csv"), "model", "security_id")
    tickets = index(read(HQ / "r43/inputs/tickets.csv"), "model", "security_id")
    verified = index([r for m in MODELS for r in read(HQ / f"r39/attempt/verified/{m}.csv")],
                     "model", "security_id")
    prior = index((r for r in read(HQ / "r33/results/sol_2/output/next.csv") if r["path"] == "nominal"), "model")
    pre = index(read(HQ / "r46/inputs/readiness.csv"), "model")
    hashes = index(read(gate / "sol_1/output/packet_hashes.csv"), "model")
    rights = index(read(gate / "sol_3/output/rights.csv"), "model", "security_id", "origin")
    prefix = HQ / "r57/inputs"
    daily = index((r for r in read(prefix / "daily.csv") if r["fee_bp"] == "3" and r["date"] == SIGNAL), "model")
    pos = index((r for r in read(prefix / "positions.csv") if r["date"] == SIGNAL and int(r["shares"])),
                "model", "security_id")
    claims = index((r for r in read(prefix / "rights.csv") if r["status_at_end"] == "OPEN"),
                   "model", "security_id", "ex")
    require(packets.keys() == tickets.keys() == verified.keys() and len(packets) == 59, "PACKETS")
    require(rights.keys() == claims.keys() and len(rights) == 18, "RIGHTS")
    require(set(pos) <= set(packets), "OLD_POSITIONS")
    need = {}
    accounts = {}
    for m in MODELS:
        base, d = pre[m,], daily[m,]
        require(base["policy"] == "STRICT" and base["submission"] == "STOP" and
                base["packet_sha256"] == hashes[m,]["sha256"], m, "OLD_SCOPE")
        require(all(prior[m,][s] == base[s] for s in ("account_sha256", "queue_sha256")),
                m, "STATE_CHAIN")
        cash = int(d["cash_micro"])
        require(not int(d["pending_micro"]) and cash == units(base["cash_usd"]), m, "CASH")
        stock, orders, dues, marks = {}, {}, {}, {}
        reserved = 0
        for key, r in packets.items():
            b, i = key
            if m != b:
                continue
            t = tickets[key]
            require(r["signal"] == t["signal"] == verified[key]["signal"] == SIGNAL and
                    r["target"] == t["target"] == verified[key]["target_shares"] and
                    r["held"] == t["held"] and r["change"] == t["change"] and
                    all(t[k] == r[k] == base[k] for k in ("account_sha256", "queue_sha256", "targets_sha256")),
                    m, i, "BOUNDARY")
            q, change, price = int(r["held"]), int(r["change"]), units(t["mark_usd"], 100)
            require(q == int(pos.get(key, {}).get("shares", "0")) and q + change >= 0, m, i, "STOCK")
            if q:
                stock[i], marks[i] = q, price
                require(price == int(pos[key]["cents"]), m, i, "MARK")
            if q or change:
                need.setdefault(i, set()).add(m)
            if change:
                limit = price * 105 // 100 if change > 0 else (price * 95 + 99) // 100
                require(int(r["limit_cents"]) == limit, m, i, "LIMIT")
                orders[i] = (change, limit, r["required_exit"] == "YES")
                reserved += max(change, 0) * limit * (10_000 + FEE)
        require(len(orders) == int(base["changes"]) and reserved == units(base["reserve_usd"]) <= cash,
                m, "RESERVE")
        for (b, i, origin), r in rights.items():
            if b != m:
                continue
            plan, amount = iso(r["planned_date"]), units(r["amount_usd"])
            require(origin <= SIGNAL < plan and amount == int(claims[m,i,origin]["grant_micro"]) and
                    all(r[k] == base[k] for k in ("account_sha256", "queue_sha256", "targets_sha256")),
                    m, i, "ENTITLEMENT")
            dues[i, origin] = (plan, amount)
        require(len(dues) == 6 and dues[FE, "2020-02-06"] == ("2020-03-01", units(base["fe_usd"])), m, "FE")
        equity = sum(stock[i] * marks[i] * 10000 for i in stock)
        unpaid = sum(v for _, v in dues.values())
        nav = cash + equity + unpaid
        require(unpaid == int(d["rights_micro"]) and equity == int(d["equity_micro"]) and
                nav == int(d["nav_micro"]) == units(prior[m,]["nav_usd"]), m, "BALANCE")
        accounts[m] = dict(cash=cash, stock=stock, orders=orders, dues=dues, marks=marks, nav=nav)
    requests = read(gate / "sol_4/output/requests.csv")
    require({r["security_id"]: set(r["required_books"].split("|")) for r in requests} == need and
            len(requests) == len(need) == 19, "PRICE_KEYS")
    return accounts


if __name__ == "__main__":
    pins("feb", "calendar")
    grid = calendar()
    accounts = initial()
    print("READY", len(grid), "windows", sum(len(a["orders"]) for a in accounts.values()), "changes")
