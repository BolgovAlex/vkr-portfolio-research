"""Проверка передачи данных R26 на закрытом коротком примере R25"""
import csv
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
R = HERE.parent / "r25"
RESULTS = HERE.parent / "r26/results"
sys.path.insert(0, str(RESULTS / "sol_2"))
sys.path.insert(0, str(ROOT))
import month_ledger as ledger
import pilot_adapter as pilot
from research.hq_reviews.r26.results.astra import intake
from research.hq_reviews.r26.results.sol_1 import decision
from research.hq_reviews.r26.results.terra_a import engine

A, B, L, S, C = [RESULTS / r / "output" for r in ("terra_a", "terra_b", "sol_1", "sol_2", "astra")]
START, JAN = intake.SHORT
SEC = ("model", "signal", "security_id")
SID = "security_id"
rows = pilot.table
index = pilot.indexed


def check(ok, *detail):
    if not ok:
        raise ValueError(detail)


def pins():
    hashes = index(rows(HERE / "inputs/kit.csv"), ("path",))
    for (name,), r in hashes.items():
        check(sha256((ROOT / name).read_bytes()).hexdigest() == r["sha256"], "SHA", name)
    return {name: r["sha256"] for (name,), r in hashes.items()}


def emit(path, data):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def canonical(row, fields):
    return {**row, **{k: ledger.text(Fraction(row[k])) for k in fields}}


def dated(path, signal):
    return [r for r in rows(path) if r["signal"] == signal]


def transfer(root, phase, hashes):
    # В префиксе отсутствуют закрытия, события и исходы за 03.02
    prefix = phase == "prefix"
    effective = (START,) if prefix else (START, JAN)
    target = root / pilot.PILOT / phase
    target.mkdir(parents=True)
    inputs = [pilot.R22_PACKETS, pilot.SHORT_CALENDAR, pilot.PILOT / phase / "packets.csv"]
    for signal in (START, JAN):
        market = pilot.R21 / signal
        inputs.append(market / "marks.csv")
        if signal in effective:
            inputs.extend([market / "closes.csv", market / "events.csv"])
    for f in inputs:
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / f, root / f)

    # Сохранить строку лимита в центах, восстановить формат номинальной отметки R25
    orders = [canonical(r, ["signal_mark_usd"]) for r in rows(L / "orders.csv")
              if r["signal"] in effective]
    packets = pilot.PILOT / phase / "packets.csv"
    engine.verify_packets(ROOT, (root / packets).read_bytes(), hashes[str(packets)], orders)
    order_index = index(orders, pilot.TRADE_KEY)
    outcomes = index(rows(A / (phase + "_checks.csv")), pilot.TRADE_KEY)
    check(order_index.keys() == outcomes.keys(), phase, "outcome keys")
    fields = (*pilot.TRADE_KEY, "archived_fill", "fill_price_usd", "commission_usd")
    fills = []
    for key, result in outcomes.items():
        check(result["match"] == result["r21_mark_adapter"] == "PASS"
              and result["status"] == "FULL", key, result)
        engine.validate_observed(order_index[key], result)
        check(int(result["archived_fill"]) == int(order_index[key]["signed_order"]), key)
        fills.append({k: result[k] for k in fields})
    events = rows(B / (phase + "_events.csv"))
    index(events, ("model", "date", SID, "type", "origin"))
    for name, items in [("orders", orders), ("fills", fills), ("events", events)]:
        emit(target / (name + ".csv"), items)
    return pilot.read_feed(root, phase)


def bound_packet(catalog, model, date, obj, marks, expected):
    # Снимок R25 хранит позиции по идентификатору и все отметки сигнала
    positions = sorted((canonical(r, ["mark_usd"]) for r in obj.holdings), key=lambda r: r[SID])
    state = canonical(obj.state, intake.STATE[2:])
    names = [name for name in intake.MARKS if model != "M" or name != "next_session"]
    full = [{k: r[k] for k in names} for r in marks]
    files = {"state.csv": intake.table([state], intake.STATE),
             "holdings.csv": intake.table(positions, intake.HELD),
             "marks.csv": intake.table(full, names)}
    for k, data in files.items():
        check(sha256(data).hexdigest() == expected[k[:-4] + "_sha256"], model, date, k)
    # Отдельная опись из журнала R25, без вычисления доверенного хеша по входу
    packet = catalog.forecast(model, date)
    inventory = dict(model=model, signal=date, complete=True, hashes=catalog._short_pins(model, date))
    result = catalog.consume(catalog.bind(packet, files, inventory))
    check(result["positions"] == len(positions), model, date, "consumer")
    return len(positions)


def decisions(books):
    states = index(rows(L / "state.csv"), ("model", "signal"))
    holdings = index(rows(L / "holdings.csv"), SEC)
    confirmations = index(rows(C / "states.csv"), ("model", "signal"))
    windows = index(rows(R / "inputs/windows.csv"), ("signal",))
    catalog, report = intake.Catalog(ROOT), []
    for date in (START, JAN):
        marks = dated(R / "results/sol_1/output/marks.csv", date)
        universe = dated(R / "inputs/universe.csv", date)
        shared = index(dated(L / "marks.csv", date), (SID,))
        admission = index(marks, (SID,))
        extra = set(admission) - set(shared)
        check(extra == (set() if date == START else {("CUSIP.744573106",)}), "unused", extra)
        for key, mark in admission.items():
            check(mark["admission"] == "CONDITIONAL", key)
            if key in extra:
                check(mark["active"] == "0", "extra active", key)
            else:
                check(shared[key] == {k: mark[k] for k in intake.MARKS}, "mark", key)
        used = set()
        for book in books:
            state = next(r for r in book[1] if r["signal"] == date)
            model = state["model"]
            key = model, date
            positions = [r for r in book[2] if r["signal"] == date]
            obj = decision.prepare(state, positions, inventory_complete=book[5].complete,
                                   inventory_as_of_utc=date + "T23:00:00+00:00",
                                   window=windows[date,], universe=universe, marks=marks)
            check(canonical(obj.state, intake.STATE[2:]) == states[key], "state", key)
            own = index(obj.holdings, SEC)
            check(own == {k: r for k, r in holdings.items() if k[:2] == key}, key)
            for r in obj.marks:
                used.add((r[SID],))
                check(r == shared[r[SID],], key, "mark")
            count = bound_packet(catalog, model, date, obj, marks, confirmations[key])
            report.append(dict(signal=date, model=model, positions=count, marks_used=len(obj.marks),
                               marks_shared=len(shared), marks_nominal=len(marks),
                               nav_usd=states[key]["nav_usd"], settled_usd=states[key]["settled_usd"],
                               rights_usd=states[key]["rights_usd"], intake="PASS"))
        check(used == set(shared), "shared", date)
    check(len(report) == len(states) == len(confirmations) == 6 and
          sum(r["positions"] for r in report) == len(holdings) == 106, "state coverage")
    return report


def compare_targets():
    lots = index(rows(L / "submissions.csv"), SEC)
    orders = index(rows(L / "orders.csv"), SEC)
    certs = index(rows(C / "certificates.csv"), ("model", "signal", "interp", "current"))
    check(len(certs) == 24 and len(lots) == 106 and len(orders) == 64, "proof coverage")
    expected = []
    for m in pilot.BOOKS:
        for t in (START, JAN):
            targets = rows(R / f"pilot/nominal/decisions/{m}_{t}/targets.csv")
            for mode in intake.MODES:
                for current in ("exact", "binary64"):
                    cert = certs[m, t, mode, current]
                    check(cert["status"] == "PASS" and int(cert["positions"]) == len(targets), m, t)
            expected.extend(targets)
    targets = index(expected, SEC)
    check(targets.keys() == lots.keys(), "target keys")
    check(set(orders) == {k for k, r in lots.items() if int(r["sent"])}, "submission keys")
    for k, row in lots.items():
        check(row["target"] == targets[k]["target_shares"] and row["rule"] == targets[k]["rule_status"]
              and int(row["raw"]) == int(row["target"]) - int(row["held_shares"]), k)
        if k in orders:
            order = orders[k]
            check(order["signed_order"] == row["sent"] and order["held_at_signal"] == row["held_shares"]
                  and order["order_limit_usd"] == row["limit_usd"]
                  and Fraction(row["mark_usd"]) == Fraction(order["signal_mark_usd"]), k)


def check_rights(books, phase):
    actual = [pilot.right_row(b[5].model, r) for b in books for r in b[5].rights]
    pilot.same(actual, rows(B / (phase + "_open_rights.csv")),
               ("model", SID, "origin"), ("amount_usd",), phase + "_rights")


def handoff(hashes):
    cal = pilot.calendar_from(ROOT)
    checkpoints = index(rows(S / "checkpoints.csv"), ("phase", "mode", "model", "date"))
    with tempfile.TemporaryDirectory() as work:
        prefix = transfer(Path(work) / "prefix", "prefix", hashes)
        prefix_books = {}
        for mode in ledger.MODES:
            books = [pilot.roll(prefix, cal, mode, m) for m in pilot.BOOKS]
            pilot.compare(ROOT, "prefix", books)
            check_rights(books, "prefix")
            prefix_books[mode] = books
        report = decisions(prefix_books[ledger.ON])
        compare_targets()
        full = transfer(Path(work) / "full", "full", hashes)
        for mode in ledger.MODES:
            results = []
            for b in prefix_books[mode]:
                model = b[5].model
                stamp = checkpoints["prefix", mode, model, JAN]["snapshot_sha256"]
                saved = ledger.restore(b[4][JAN], cal, expected_sha256=stamp)
                check(saved == b[5] and not b[6], "prefix", model)
                tail = pilot.roll(full, cal, mode, model, prior=saved)
                final = checkpoints["full", mode, model, pilot.PILOT_END]
                check(tail[4][pilot.PILOT_END]["sha256"] == final["snapshot_sha256"]
                      and len(tail[0]) == 1 and not tail[6], "restore", model)
                results.append((b[0]+tail[0], b[1], b[2], b[3], tail[4], tail[5], []))
            check_rights(results, "full")
            pilot.compare(ROOT, "full", results)
            daily = [d.row() for result in results for d in result[0]]
            pilot.same(daily, rows(S / "daily.csv"), ("book", "date"), ledger.DAILY_FIELDS[2:], mode)
            check(len(daily) == 69 and sum(len(r[5].queue) for r in results) == 14, mode)
    return report


if __name__ == "__main__":
    report = handoff(pins())
    emit(Path(sys.argv[1]) / "decisions.csv", report)
    print("MATCH 6 inputs, 106 positions, 24 certificates, 64 orders, 2 modes x (66+3) valuations")
