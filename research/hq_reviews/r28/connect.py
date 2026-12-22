"""Приемка R27 на сохраненных целях и исходах R25, без поиска и новых сделок"""
import csv
from collections import defaultdict
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
X = Path("research/hq_reviews")
R, T, Z = (X / r for r in ("r25", "r26", "r27"))
D = Z / "results"
A, B, C, L, S = [D / n / "output" for n in ("terra_a", "terra_b", "astra", "sol_1", "sol_2")]
sys.path.insert(0, str(ROOT / T / "results/sol_1"))
sys.path.insert(0, str(ROOT))
from research.hq_reviews.r26.results.sol_1 import checks
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs, window
from research.hq_reviews.r27.results.terra_a import bridge

SEC = ("model", "signal", "security_id")
EVENT = ("model", "date", "security_id", "type", "origin")
START, JAN, FEB = window.START, inputs.JAN, inputs.FEB


def require(ok, *key):
    if not ok:
        raise ValueError(key)


def index(items, fields):
    result = {}
    for item in items:
        key = tuple(item[k] for k in fields)
        require(key not in result, "duplicate", key)
        result[key] = item
    return result


def rows(name):
    with (ROOT / name).open(newline="") as f:
        return list(csv.DictReader(f, strict=True))


def emit(path, items):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=tuple(items[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(items)


def checked():
    pins = {}
    for row in rows(HERE / "inputs/kit.csv"):
        key = Path(row["path"])
        require(key not in pins and sha256((ROOT / key).read_bytes()).hexdigest() == row["sha256"],
                "source", key)
        pins[key] = row["sha256"]
    return pins


class Targets:
    """Передаем в существующий модуль R20 только подтвержденные количества R27"""

    def __init__(self):
        self.by_key = index(rows(C / "targets.csv") + rows(L / "targets.csv"), SEC)
        require(len(self.by_key) == 106, "target count")

    def table(self, path, *columns):
        require(columns == SEC, "target columns")
        return {k: v for k, v in self.by_key.items()
                if path == f"{checks.PILOT}/decisions/{k[0]}_{k[1]}/targets.csv"}

    @staticmethod
    def read(name):
        require(name == checks.R20, "unexpected program", name)
        return (ROOT / name).read_bytes()


def orders_for(targets, decisions, signal):
    orders = []
    with tempfile.TemporaryDirectory() as work:
        for model, decision in decisions.items():
            require((decision.state["model"], decision.state["signal"]) == (model, signal), model, signal)
            _, sent = checks.run_submission(targets, decision, Path(work) / model)
            orders.extend(sent)
    locked = [r for r in rows(T / "results/sol_1/output/orders.csv") if r["signal"] == signal]
    inputs.compare(orders, locked, SEC, ("signal_mark_usd",), "R20 submissions")
    return index(orders, SEC)


def package(pins, phase, signal, orders):
    # Опись R25 и сырые заявки R26 закреплены отдельно от исходов Terra A
    def pin(name):
        return (ROOT / name).read_bytes(), pins[name]
    source = T / "results/sol_1/output/orders.csv"
    manifest = inputs.ARCHIVE / phase / "packets.csv"
    packet = bridge.prepare(ROOT, *pin(source), *pin(manifest), legacy=True,
                            signal_filter=START if phase == "prefix" else None)
    normalized = [r for r in packet.orders if r["signal"] == signal]
    inputs.compare(normalized, orders.values(), SEC, ("signal_mark_usd",), "legacy format")
    prices = bridge.open_window(packet, signal, *pin(R / "inputs/sessions.csv"),
                                *pin(R / "results/terra_a/closes.csv"))
    saved = rows(A / ("prefix_fills.csv" if phase == "prefix" else "fills.csv"))
    fills = [f for f in saved if f["signal"] == signal]
    require(len(fills) == len(orders) == (30 if phase == "prefix" else 34), "coverage", phase)
    return inputs.PilotTape(packet.packets, normalized, fills, {}), prices


def rights(phase, start, end):
    events = index(rows(B / f"archive_{phase}_events.csv"), EVENT)
    terms = index(rows(B / f"archive_{phase}_event_terms.csv"), EVENT)
    require(events.keys() == terms.keys() and len(events) == (21 if phase == "prefix" else 24), phase)
    out = defaultdict(list)
    for k, row in events.items():
        if k[3] == ledger.PAYMENT:
            previous = (k[0], k[4], k[2], ledger.ENTITLEMENT, k[4])
            require(previous in terms and terms[k]["planned"] == terms[previous]["planned"] == k[1]
                    and Fraction(terms[k]["per_share"]) == Fraction(terms[previous]["per_share"])
                    and Fraction(row["amount_usd"]) == Fraction(events[previous]["amount_usd"]), k)
        model, day, sid, kind, origin = k
        if start < day <= end:
            t = terms[k]
            extra = (t["planned"], Fraction(t["per_share"])) if kind == ledger.ENTITLEMENT else ()
            out[model, day].append(ledger.Event(*k, Fraction(row["amount_usd"]), *extra))
    return out


def attach(tape, prices, grid, signal, end, phase):
    events = rights(phase, signal, end)
    count = 0
    for day in grid.sessions.sessions:
        if not signal < day <= end:
            continue
        quotes = []
        for security in grid.universe[signal]:
            sid = security["security_id"]
            quote = prices.quote(day, sid)
            require(quote["status"] == "OK", "short price", day, sid)
            quotes.append(window.Close(signal, day, sid, quote["value_usd"], "PASS"))
        for model in inputs.BOOKS:
            key = model, day
            today = events.pop(key, ())
            tape.sessions[key] = window.DatedSession(day, tuple(quotes), tuple(today), True)
            count += len(today)
    require(not events and count == (21 if phase == "prefix" else 3), "unprocessed event")


def run(pins):
    grid, targets = inputs.grid(ROOT), Targets()
    checkpoints = index(rows(T / "results/sol_2/output/checkpoints.csv"), ("phase","mode","model","date"))
    daily, carried, report, positions = {}, {}, [], []
    for mode in ledger.MODES:
        for m in inputs.BOOKS:
            state = ledger.initial(m, START, mode, "100000", {})
            first = ledger.measure(state, {})
            daily[mode, m] = [first.row()]
            carried[mode, m] = ledger.snapshot(state), window.decision_input(state, first, grid.signal_data(START))

    accounts = []
    for phase, signal, end in (("prefix", START, JAN), ("full", JAN, FEB)):
        by_model = {}
        for m in inputs.BOOKS:
            decision = carried[ledger.ON, m][1]
            require(decision == carried[ledger.AFTER, m][1], "state modes", m, signal)
            accounts.append(decision.state)
            by_model[m] = decision
            positions.extend(decision.holdings)
        orders = orders_for(targets, by_model, signal)
        tape, prices = package(pins, phase, signal, orders)
        attach(tape, prices, grid, signal, end, phase)
        for mode in ledger.MODES:
            rights_rows = []
            for m in inputs.BOOKS:
                w = grid.window(signal, m, mode)
                snap, decision = carried[mode, m]
                files = tape.packet(w)
                trust = inputs.trusted(checkpoints["prefix", mode, m, signal]["snapshot_sha256"], files)
                nxt = grid.signal_data(JAN) if phase == "prefix" else None
                result = window.execute_window(w, grid.sessions, snap, files, trust,
                                               tape.feed(m), through=end, next_signal=nxt)
                require(not result.issues and (result.next_decision is not None) == (nxt is not None),
                        m, signal, result.issues)
                expected = checkpoints[phase, mode, m, end]
                require(result.checkpoint_sha256 == expected["snapshot_sha256"], m, mode, end, "checkpoint")
                carried[mode, m] = result.checkpoint, result.next_decision
                daily[mode, m].extend(value.row() for value in result.daily)
                opened = inputs.rights_rows(result.checkpoint)
                rights_rows.extend(opened)
                report.append(dict(model=m, signal=signal, mode=mode, through=end,
                                   positions=len(decision.holdings), orders=sum(k[0] == m for k in orders),
                                   sessions=len(result.daily), rights=len(opened),
                                   pending_sales=len(result.checkpoint["queue"]),
                                   nav_usd=ledger.text(result.daily[-1].nav),
                                   from_sha256=trust.snapshot, snapshot_sha256=result.checkpoint_sha256))
            inputs.compare(rights_rows, rows(B / f"archive_{phase}_open_rights.csv"),
                           ("model", "security_id", "origin"), ("amount_usd",), phase + " rights")
            actual = [v for m in inputs.BOOKS for v in daily[mode, m]]
            require(len(actual) == (66 if phase == "prefix" else 69), phase, mode)
            inputs.compare(actual, rows(inputs.ARCHIVE / phase / "expected_daily.csv"),
                           ("book", "date"), ledger.DAILY_FIELDS[2:], "R25 daily")
            if phase == "full":
                inputs.compare(actual, rows(S / "daily.csv"), ("book", "date"),
                               ledger.DAILY_FIELDS[2:], "R27 daily")
    require(len(positions) == 106 and len(accounts) == 6, "own states")
    inputs.compare(accounts, rows(S / "state.csv"), ("model", "signal"),
                   ledger.STATE_FIELDS[2:], "own state")
    inputs.compare(positions, rows(inputs.ARCHIVE / "prefix/holdings.csv"), SEC,
                   ("held_shares", "mark_usd"), "own holdings")
    return report


if __name__ == "__main__":
    report = run(checked())
    emit(Path(sys.argv[1]) / "links.csv", report)
    print("MATCH 106 targets, 64 orders, 24 events, 2 modes x 69 daily rows, 12 checkpoint transfers")
