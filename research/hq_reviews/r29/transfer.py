"""Связать выход учета с командами подготовки. Только сохраненные входы и независимые примеры"""
import json
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from research.hq_reviews.r26.results.astra import intake
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_1 import adapter
from research.hq_reviews.r27.results.sol_2 import inputs, window
from research.hq_reviews.r28 import connect
from research.hq_reviews.r28.results.astra import kelly
from research.hq_reviews.r28.results.sol_1 import binding
from research.hq_reviews.r28.results.sol_2 import assembly
from research.hq_reviews.r28.results.terra_a import quote

X = Path("research/hq_reviews")
R, F, T, Z = [X / name for name in ("r25", "r26", "r27", "r28")]
C, L, S, A, B = [Z / "results" / name / "output" for name in ("astra","sol_1","sol_2","terra_a","terra_b")]
BOOK = ("model","signal")
START, JAN, FEB = inputs.START, inputs.JAN, inputs.FEB
require, index, rows, emit = connect.require, connect.index, connect.rows, connect.emit


def digest(raw):
    return sha256(raw).hexdigest()


def sources():
    files = index(rows(HERE/"inputs/kit.csv"), ("path",))
    return {Path(name): data["sha256"] for (name,), data in files.items()}


def load(pins, path):
    raw = (ROOT/path).read_bytes()
    require(digest(raw) == pins[path], "input SHA", path)
    return raw, pins[path]


def check_handoff(h, snapshot, commitment):
    state = h.decision.state
    stamp = intake.encode(dict(model=state["model"], signal=state["signal"],
                               inventory_sha256=digest(h.inventory), snapshot_sha256=snapshot))
    require(h.snapshot_sha256 == snapshot and h.inventory_sha256 == digest(h.inventory)
            and h.binding_sha256 == digest(stamp) == commitment, "handoff commitment")


def stage(decision, raw, expected, forecast, work):
    key = m, signal = decision.state["model"], decision.state["signal"]
    require(digest(raw) == expected, key, "external inventory")
    value = binding.bind_decision(ROOT, decision, raw, expected)
    require(isinstance(value, adapter.PinnedPacket), key, "class")
    if m == "M":
        job = adapter.prepare(ROOT, value, work)
        files, matrices, count, cases = job.input_sha256, job.matrix_sha256, job.positions, job.cases
    else:
        job = kelly.prepare(ROOT, value, work)
        files, matrices, count, cases = (job[k] for k in ("hashes","matrices","positions","modes"))
        require(job["key"] == list(key) and job["searches"] == 0, key)
    require(files == {k:digest(v) for k,v in value.packet.files.items()}, key, "staged hashes")
    require(files["forecast.json"] == forecast["forecast_sha256"] and
            all(matrices[n] == forecast[n+"_sha256"] for n in ("separate","once")), key, "matrix")
    require(count == len(decision.holdings) and len(cases) == 4, key, "composition")
    return value


class Intake:
    def __init__(self, work):
        self.work = work
        self.forecasts = index(rows(F/"results/astra/output/intake.csv"), BOOK)
        self.receipts = index(rows(L/"bindings.csv"), BOOK)
        self.kelly = index(rows(C/"readiness.csv"), BOOK)
        self.fixtures = index(rows(Z/"inputs/fixtures.csv"), BOOK)
        self.controls = index(rows(S/"inventory_checks.csv"), BOOK)
        self.report = {}
        require(len(self.forecasts) == 36 and self.forecasts.keys() == self.receipts.keys(), "36 states")
        require(len(self.fixtures) == 30 and self.fixtures.keys() == self.controls.keys(), "30 tests")

    def accept(self, decision, handoff=None):
        state = decision.state
        key = m, signal = state["model"], state["signal"]
        forecast, receipt = self.forecasts[key], self.receipts[key]
        fresh = key in self.fixtures
        raw = assembly.inventory_bytes(decision, forecast["forecast_sha256"])
        if handoff:
            require(handoff.decision == decision and handoff.inventory == raw, key, "ledger bytes")
        if fresh:
            expected = self.fixtures[key]["inventory_sha256"]
            require(self.controls[key]["inventory_sha256"] == expected == receipt["received_inventory_sha256"],
                    key, "independent fixture")
        else:
            require(signal in (START, JAN) and bool(handoff) == (signal == JAN), key, "short input")
            expected = handoff.inventory_sha256 if handoff else digest(raw)
        value = stage(decision, raw, expected, forecast, self.work/(m+signal))
        require(receipt["binding"] == "PASS" and receipt["bound_inventory_sha256"] == value.inventory_sha256
                and digest(value.inventory) == value.inventory_sha256, key, "bound")
        if fresh:
            require(value.inventory == raw and receipt["evidence"] == "UNKNOWN", key, "external")
        else:
            original = intake.Catalog(ROOT)
            trusted = original.nominal(original.forecast(*key))
            require(value.packet.files == trusted.files and value.packet.lock == trusted.lock, key, "nominal")
        before = json.loads(raw)["hashes"]
        changed = sorted(name for name,v in json.loads(value.inventory)["hashes"].items() if v != before[name])
        require(not changed or not fresh and set(changed) <= {"marks.csv","holdings.csv"}, key, changed)
        lock = digest(value.packet.lock)
        if m != "M":
            item = self.kelly[key]
            require(item["lock_sha256"] == lock and item["interface_status"] == "PASS"
                    and item["inventory_sha256"] == (expected if fresh else lock), key, "Kelly")
        require(key not in self.report, key)
        self.report[key] = dict(model=m, signal=signal, scope=receipt["scope"], nav_usd=state["nav_usd"],
                                positions=len(decision.holdings), ledger_sha256=expected,
                                bound_sha256=value.inventory_sha256, packet_lock_sha256=lock,
                                reserialized="|".join(changed),
                                prepare="PASS", evidence=receipt["evidence"], search="NOT_RUN")

    def isolated(self, grid):
        for (m,t), row in self.fixtures.items():
            sid = row["security_id"]
            mark, = [v for v in grid.marks[t] if v["security_id"] == sid]
            require(row["complete"] == "1" and row["held_shares"] == "7" and mark["active"] == "0", m,t)
            state = ledger.initial(m,t,ledger.ON,row["settled_usd"],{sid:7})
            daily = ledger.measure(state, {sid:ledger.money(mark["mark_usd"])})
            require(daily.nav == ledger.money(row["nav_usd"]), m,t)
            self.accept(window.decision_input(state,daily,grid.signal_data(t)))


def market(pins, phase, signal, decisions):
    archive = inputs.ARCHIVE / phase
    parent = L if phase == "full" else archive
    orders, order_hash = load(pins, parent/"orders.csv")
    manifest, manifest_hash = load(pins, parent/"packets.csv")
    require((order_hash, manifest_hash) == (pins[archive/"orders.csv"], pins[archive/"packets.csv"]),
            "independent manifests", phase)
    engine = quote.bridge(ROOT)
    packet = engine.prepare(ROOT, orders, order_hash, manifest, manifest_hash)
    book = quote.open_window(ROOT, packet, signal, *load(pins,R/"inputs/sessions.csv"),
                             *load(pins,R/"results/terra_a/closes.csv"), *load(pins,T/"inputs/conditions.csv"))
    holdings = [row for d in decisions.values() for row in d.holdings]
    controls = [r for r in rows(archive/"holdings.csv") if r["signal"] == signal]
    inputs.compare(holdings, controls, connect.SEC, ("held_shares","mark_usd"), "pretrade")
    marks = [r for r in rows(R/"results/sol_1/output/marks.csv") if r["signal"] == signal]
    result = book.fills(holdings, marks, inventory_complete=True)
    require(all(v["status"] in ("FULL","REJECT") for v in result), "fill", signal)
    fills = [{k:str(r[k]) for k in window.FILL_FIELDS} for r in result]
    prior = "prefix_fills.csv" if phase == "prefix" else "fills.csv"
    saved = [r for r in rows(T/"results/terra_a/output"/prior) if r["signal"] == signal]
    inputs.compare(fills, saved, window.FILL_FIELDS[:4], window.FILL_FIELDS[4:], "outcomes")
    require(len(fills) == (30 if phase == "prefix" else 34), "fill count", signal)
    return inputs.PilotTape(packet.packets, packet.orders, fills, {}), book.quote


def rights(pins, phase, signal, end, model):
    def selected(filename):
        raw, _ = load(pins,B/f"archive_{phase}_{filename}.csv")
        fields = assembly.EVENT_FIELDS if filename == "events" else assembly.TERM_FIELDS
        return [v for v in window.csv_rows(raw, fields) if v["model"] == model]
    events, terms = selected("events"), selected("event_terms")
    require(index(events,assembly.EVENT_KEY).keys() == index(terms,assembly.EVENT_KEY).keys(), "events",model)
    origins = window.encode_csv(assembly.TERM_FIELDS, [v for v in terms if v["type"] == ledger.ENTITLEMENT])

    def event_day(day):
        require(signal < day <= end, "event date",day)
        return assembly.EventDay(model,signal,day,tuple(r for r in events if r["date"] == day),
                                 tuple(r for r in terms if r["date"] == day), (), True)
    return origins, event_day, sum(signal < r["date"] <= end for r in events)


def pilot(grid, intake_test, pins):
    links = index(rows(Z/"inputs/links.csv"), (*BOOK,"mode"))
    saved = index([r for r in rows(S/"windows.csv") if r["kind"] == "archive"], (*BOOK,"mode"))
    require(len(saved) == 12 and saved.keys() == links.keys(), "windows")
    carried, daily, anchors, decisions, report = {}, {}, {}, {}, []
    for mode in ledger.MODES:
        for m in inputs.BOOKS:
            initial = ledger.initial(m, START, mode, "100000", {})
            first = ledger.measure(initial,{})
            daily[mode,m] = [first.row()]
            carried[mode,m] = ledger.snapshot(initial)
            decision = window.decision_input(initial,first,grid.signal_data(START))
            if mode == ledger.ON:
                intake_test.accept(decision)
                decisions[m] = decision
            else:
                require(decision == decisions[m], m, "initial")

    for phase, signal, end in (("prefix",START,JAN),("full",JAN,FEB)):
        tape, price = market(pins,phase,signal,decisions)
        for m in inputs.BOOKS:
            origin, event_day, n = rights(pins,phase,signal,end,m)
            if signal == START:
                anchors[m] = digest(origin)
            require(digest(origin) == anchors[m], m, "old entitlement")
            nxt = (assembly.NextSignal(grid.signal_data(JAN), intake_test.forecasts[m,JAN]["forecast_sha256"])
                   if end == JAN else None)
            for mode in ledger.MODES:
                key = m, signal, mode
                w = grid.window(signal,m,mode)
                checks = saved[key]
                files = tape.packet(w)
                trust = inputs.trusted(links[key]["from_sha256"],files)
                result = assembly.assemble_window(w,grid.sessions,carried[mode,m],files,trust,
                         quote=price,event_day=event_day,origin_tape=origin,origin_sha256=anchors[m],
                         through=end,next_signal=nxt)
                require(result.status == "PASS" and not result.issues, key, result.issues)
                require(result.checkpoint_sha256 == links[key]["snapshot_sha256"] == checks["snapshot_sha256"]
                        and bool(result.handoff) == (end == JAN), key, "snapshot")
                daily[mode,m].extend(r.row() for r in result.daily)
                carried[mode,m] = result.checkpoint
                if end == JAN:
                    h = result.handoff
                    check_handoff(h, result.checkpoint_sha256, checks["binding_sha256"])
                    require(h.inventory_sha256 == checks["inventory_sha256"] and result.checkpoint_sha256 ==
                            links[m,JAN,mode]["from_sha256"], key,"handoff")
                    if mode == ledger.ON:
                        intake_test.accept(h.decision,h)
                        decisions[m] = h.decision
                    else:
                        require(h.decision == decisions[m], key, "regime")
                report.append(dict(model=m,signal=signal,mode=mode,through=end,
                                   orders=len(window.csv_rows(files.orders, window.packets.FIELDS)),
                                   events=n,sessions=len(result.daily),open_rights=len(result.checkpoint["rights"]),
                                   pending_sales=len(result.checkpoint["queue"]),
                                   nav_usd=ledger.text(result.last_valuation.nav),snapshot_sha256=result.checkpoint_sha256))
        for mode in ledger.MODES:
            values = [r for m in inputs.BOOKS for r in daily[mode,m]]
            require(len(values) == (66 if end == JAN else 69), phase, mode)
            inputs.compare(values, rows(inputs.ARCHIVE/phase/"expected_daily.csv"),
                           ("book","date"),ledger.DAILY_FIELDS[2:],"ledger")
    for mode in ledger.MODES:
        subset = [r for r in report if r["mode"] == mode]
        require(sum(r["events"] for r in subset) == 24 and sum(r["orders"] for r in subset) == 64, mode)
    return report


def run(out):
    pins = sources()
    grid = inputs.grid(ROOT)
    with tempfile.TemporaryDirectory() as work:
        test = Intake(Path(work))
        periods = pilot(grid,test,pins)
        test.isolated(grid)
        require(test.report.keys() == test.forecasts.keys(), "incomplete handoff")
    for path in pins:
        load(pins,path)
    emit(out/"windows.csv",periods)
    emit(out/"transfers.csv",list(test.report.values()))
    print("MATCH 6 nominal + 30 independent inputs, 64 outcomes, 24 events, 2 x 69 daily rows, 0 searches")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
