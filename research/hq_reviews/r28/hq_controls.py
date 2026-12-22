"""Сверка границ R27 и общие контрольные входы следующего цикла"""
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from connect import A, B, C, L, S, R, T, Z, ROOT, SEC, checked, emit, index, inputs, ledger, require, rows
from research.hq_reviews.r26.results.astra import intake
from research.hq_reviews.r26.results.sol_1 import decision
from research.hq_reviews.r27.results.astra import kelly
from research.hq_reviews.r27.results.sol_1 import adapter
from research.hq_reviews.r27.results.terra_b import window as rights

KEY = ("signal", "date", "security_id")
BOOK = ("model", "signal")


def forecasts():
    controls = index(rows(T / "results/astra/output/intake.csv"), BOOK)
    tasks = index(rows(C / "readiness.csv") + rows(L / "readiness.csv"), BOOK)
    lots = index(rows(C / "targets.csv") + rows(L / "targets.csv"), SEC)
    require(tasks.keys() == controls.keys() and len(tasks) == 36 and len(lots) == 106, "grid")
    summary = []
    for key, row in tasks.items():
        m, t = key
        expected = controls[key]
        for field in ("execution", "method", "forecast_sha256", "separate_sha256", "once_sha256"):
            require(row[field] == expected[field], key, field)
        if m == "M":
            require(row["search"] == "NOT_RUN" and row["representations"] == "4", key)
            prepared, evidence = row["prepare"], row["verify"]
        else:
            require(row["searches"] == "0" and row["new_convergence"] == "UNKNOWN", key)
            prepared, evidence = row["interface_status"], row["proof_status"]
        old = t in intake.SHORT
        n = sum(k[:2] == key for k in lots)
        require(prepared == "PASS" and evidence == ("PASS" if old else "UNKNOWN")
                and int(row["certificates"]) == (4 if old else 0)
                and int(row["targets"]) == n == (int(row["positions"]) if old else 0), key)
        summary.append(dict(model=m, signal=t, execution=row["execution"], method=row["method"],
                            state="SAVED" if old else "CASH_ONLY_TEST", ready=prepared,
                            certificates=row["certificates"], targets=n, evidence=evidence,
                            new_search="NOT_RUN"))
    return sorted(summary, key=lambda a: (a["signal"], a["model"]))


def conditions():
    expected = index(rows(Z / "inputs/conditions.csv"), KEY)
    prices = index(rows(A / "prices.csv"), KEY)
    gate = index(rows(B / "gates.csv"), KEY)
    errors = index([r for r in rows(B / "issues.csv") if r["status"] == "STOP"], KEY)
    account = index([r for r in rows(S / "issues.csv") if r["source"] == "inputs/conditions.csv"], KEY)
    require(len(expected) == 43 and expected.keys() == prices.keys() == account.keys(), "price keys")
    require(len(gate) == 13 and len(errors) == 14 and gate.keys() < errors.keys(), "event keys")
    tape = index(rows(R / "results/terra_b/final/events.csv"), KEY)
    blocked = set()
    for key, row in tape.items():
        try:
            rights.base_gate(row)
        except rights.Stop:
            blocked.add(key)
    require(len(tape) == 152 and blocked == errors.keys() ==
            {k for k, v in expected.items() if v["event"] == "STOP"}, "source status")
    result = []
    for key, condition in expected.items():
        price = prices[key]
        require(price["original_price_status"] == price["conditional_status"] ==
                account[key]["price_status"] == "UNKNOWN" and not price["conditional_price_usd"], key)
        require(price["event_source_status"] == account[key]["event_status"] == condition["event"], key)
        if key in gate:
            g = gate[key]
            require(g["baseline_q0"] == g["baseline_q1"] == g["synthetic_positive"] ==
                    g["synthetic_unknown"] == g["incomplete_queue"] == "STOP"
                    and g["synthetic_zero"] == "NO_NEW_RIGHT_CONDITIONAL"
                    and g["possible_stock"] == condition["possible_stock"]
                    and g["amount_usd"] == condition["candidate_usd"]
                    and g["scheduled_date"] == condition["planned"], key)
        require((price["conditional_reason"] == "EXTERNAL_CONFIRMATION_REQUIRED")
                == (condition["possible_stock"] == "1"), "conditional price", key)
    for window in rows(R / "inputs/windows.csv"):
        t = window["signal"]
        gaps = [k for k in expected if k[0] == t]
        events = sorted(blocked.intersection(gaps))
        day = events[0][1] if events else ""
        first = [expected[k]["symbol"] for k in events if k[1] == day]
        result.append(dict(signal=t, end=window["end"], price_gaps=len(gaps),
                           blocked_events=len(events), first_blocked_day=day,
                           first_symbols="|".join(first), simultaneous=len(first),
                           cash_flags=sum(k in gate for k in events),
                           possible_stock=sum(int(expected[k]["possible_stock"]) for k in gaps),
                           basis_events=sum(k not in gate for k in events)))
    return result


def make_packet(catalog, grid, model, date, qty):
    """Только искусственный счет. Цена и даты из закрепленного среза"""
    mark, = [r for r in grid.marks[date] if r["security_id"] == inputs.FE]
    require(mark["admission"] == "CONDITIONAL" and mark["active"] == "0", date)
    total = Fraction(100000) + qty * Fraction(mark["mark_usd"])
    state = dict(model=model, signal=date, nav_usd=ledger.text(total),
                 settled_usd="100000", unsettled_usd="0", rights_usd="0")
    pos = [dict(model=model, signal=date, security_id=inputs.FE, held_shares=str(qty))] if qty else []
    obj = decision.prepare(state, pos, inventory_complete=True, inventory_as_of_utc=date+"T23:00:00+00:00",
                           window=grid.windows[date], universe=grid.universe[date], marks=grid.marks[date])
    files = {"state.csv": intake.table([obj.state], intake.STATE),
             "holdings.csv": intake.table(obj.holdings, intake.HELD),
             "marks.csv": intake.table(obj.marks, intake.MARKS)}
    forecast = catalog.forecast(model, date)
    # Генератор штабного примера фиксирует вход до передачи потребителям
    inv = dict(model=model, signal=date, complete=True,
               hashes={k:sha256(v).hexdigest() for k,v in {**forecast.files, **files}.items()})
    return catalog.bind(forecast, files, inv), intake.encode(inv), state


def prepare(packet, raw, expected_pin, work):
    require(sha256(raw).hexdigest() == expected_pin, "inventory hash")
    if packet.model == "M":
        adapter.prepare(ROOT, adapter.PinnedPacket(packet, raw, expected_pin), work)
    else:
        kelly.prepare(ROOT, packet, work)


def probes():
    grid = inputs.grid(ROOT)
    trial, fixtures = [], []
    for date in sorted(grid.windows)[2:]:
        for model in "HBM":
            for qty in (0, 7):
                catalog = intake.Catalog(ROOT)
                packet, raw, state = make_packet(catalog, grid, model, date, qty)
                pin = sha256(raw).hexdigest()
                if qty:
                    fixtures.append(dict(**state, security_id=inputs.FE, held_shares=qty,
                                         complete=1, scope="SYNTHETIC_ISOLATED", inventory_sha256=pin))
                if date != "2020-02-28":
                    continue
                count = catalog.consume(packet)["positions"]
                require(count == (17 if qty else 16), model, qty)
                with tempfile.TemporaryDirectory() as work:
                    status, reason = "PASS", ""
                    try:
                        prepare(packet, raw, pin, Path(work) / "job")
                    except kelly.Refusal as exc:
                        require(exc.status == "STOP" and "independent manifest mismatch" in str(exc), exc)
                        status, reason = "STOP", "FIXED_EMPTY_INVENTORY"
                require(status == ("STOP" if qty and model in "HB" else "PASS"), model, qty, status)
                trial.append(dict(signal=date, model=model, fe_shares=qty, nav_usd=state["nav_usd"],
                                  r26_positions=count, r27_prepare=status, reason=reason,
                                  search="NOT_RUN", scope="SYNTHETIC_ISOLATED"))
    return trial, fixtures


if __name__ == "__main__":
    checked()
    dest = Path(sys.argv[1])
    ready, events = forecasts(), conditions()
    trial, fixtures = probes()
    for name, items in (("ready", ready), ("blockers", events), ("probe", trial), ("fixtures", fixtures)):
        emit(dest / (name + ".csv"), items)
        print(name, len(items))
