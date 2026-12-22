"""Проверить передачу счета из Sol 2 и восстановить сохраненные подачи"""

import argparse
import csv
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from binding import (
    DECISION, MODELS, POSITION_KEY, R27, SHORT, STATE_KEY, Refusal, Sources, archive_inventory, bind_decision,
    compare, csv_rows, digest, index, require, serialize, window_inputs,
)
from submission import PILOT, build


HQ = "research/hq_reviews/r28"
STATE = (*STATE_KEY, "nav_usd", "settled_usd", "unsettled_usd", "rights_usd")
STATE_AMOUNTS = STATE[2:]
SAVED_STATE = f"{R27}/results/sol_2/output/state.csv"
SOURCE_ISSUES = f"{R27}/results/sol_1/output/issues.csv"
BINDINGS = (
    "model", "signal", "execution", "scope", "binding", "prepare_r27", "evidence", "convergence", "positions",
    "positive_positions", "nav_usd", "received_inventory_sha256", "bound_inventory_sha256", "state_sha256",
    "holdings_sha256", "marks_sha256", "forecast_sha256",
)
PROBES = ("name", "model", "signal", "expected", "status", "key", "reason", "match")
ISSUES = ("kind", "model", "signal", "key", "action", "status", "reason")


def issue(issues, action, error, key=(), kind="module"):
    where = getattr(error, "key", key)
    reason = error.strerror if isinstance(error, OSError) else str(error)
    model, signal = (*key, "", "")[:2]
    issues.append(dict(kind=kind, model=model, signal=signal, key="/".join(map(str, where)), action=action,
                       status=getattr(error, "status", "STOP"), reason=reason))


def next_decision(sources, catalog, state, positions):
    module = sources.module(DECISION)
    signal = state["signal"]
    return module.prepare(state, positions, inventory_complete=True, inventory_as_of_utc=signal+"T23:00:00+00:00",
                          **window_inputs(catalog, signal))


def synthetic_input(sources, intake, catalog, row):
    key = row["model"], row["signal"]
    require(row["complete"] == "1" and row["scope"] == "SYNTHETIC_ISOLATED", key, "неполный штабной снимок")
    state = {field:row[field] for field in STATE}
    position = {field:row[field] for field in (*POSITION_KEY, "held_shares")}
    decision = next_decision(sources, catalog, state, (position,))
    forecast = catalog.forecast(*key)
    files = {**forecast.files, **serialize(intake, decision)}
    inventory = intake.encode(dict(model=key[0], signal=key[1], complete=True,
                                   hashes={name:digest(raw) for name,raw in files.items()}))
    return decision, inventory, row["inventory_sha256"]


def read_control(sources):
    archived = index(csv_rows(sources.read(SAVED_STATE)), STATE_KEY)
    holdings = index(csv_rows(sources.read(f"{PILOT}/prefix/holdings.csv")), POSITION_KEY)
    ready = index(csv_rows(sources.read(f"{HQ}/inputs/ready.csv")), STATE_KEY)
    fixtures = index(csv_rows(sources.read(f"{HQ}/inputs/fixtures.csv")), STATE_KEY)
    saved = {(model, signal) for model in MODELS for signal in SHORT}
    require(archived.keys() == saved and len(holdings) == 106 and {k[:2] for k in holdings} == saved,
            ("archived",), "неполные шесть сохраненных состояний")
    require(len(fixtures) == 30 and len(ready) == 36 and not saved & fixtures.keys()
            and ready.keys() == saved | fixtures.keys(), ("fixtures",), "неполная опись примеров")
    return archived, holdings, ready, fixtures


def archived_input(sources, intake, catalog, archived, holdings, key):
    state = archived[key]
    positions = [position for k,position in holdings.items() if k[:2] == key]
    decision = next_decision(sources, catalog, state, positions)
    native = catalog.nominal(catalog.forecast(*key))
    inventory, expected = archive_inventory(sources, intake, native)
    return decision, inventory, expected


def binding_row(bound, decision, external_sha256, evidence, ready):
    packet = bound.packet
    lock = json.loads(packet.lock)
    hashes = lock["hashes"]
    return dict(model=packet.model, signal=packet.signal, execution=lock["execution"],
                scope="NOMINAL" if packet.signal in SHORT else "SYNTHETIC_ISOLATED",
                binding="PASS", prepare_r27=ready, evidence=evidence, convergence="NOT_RUN",
                positions=len(decision.holdings), positive_positions=sum(int(r["held_shares"]) > 0 for r in decision.holdings),
                nav_usd=decision.state["nav_usd"], received_inventory_sha256=external_sha256,
                bound_inventory_sha256=bound.inventory_sha256, state_sha256=hashes["state.csv"],
                holdings_sha256=hashes["holdings.csv"], marks_sha256=hashes["marks.csv"],
                forecast_sha256=hashes["forecast.json"])


def probe_rows(sources, candidate, issues):
    decision, inventory, pin, sid = candidate
    key = decision.state["model"], decision.state["signal"]
    exit_row = next(row for row in decision.holdings if row["security_id"] == sid)
    probes = (
        ("missing_exit", replace(decision, holdings=tuple(row for row in decision.holdings if row != exit_row)),
         inventory, pin, "STOP"),
        ("duplicate_position", replace(decision, holdings=(*decision.holdings, exit_row)), inventory, pin, "STOP"),
        ("changed_inventory", decision, inventory+b"\n", pin, "STOP"),
        ("missing_independent_pin", decision, inventory, None, "UNKNOWN"),
    )
    results = []
    for name, changed, raw, expected, status in probes:
        issue_key, reason, observed = key, "", "PASS"
        try:
            bind_decision(sources.root, changed, raw, expected)
        except Refusal as err:
            issue_key, reason, observed = err.key, str(err), err.status
        match = status == observed and (name not in ("missing_exit", "duplicate_position") or issue_key == (*key, sid))
        if not match:
            issue(issues, name, Refusal("STOP", issue_key, f"ожидался {status}, получен {observed}"), key)
        results.append(dict(name=name, model=key[0], signal=key[1], expected=status, status=observed,
                            key="/".join(map(str, issue_key)), reason=reason, match=int(match)))
    return results


def collect(root):
    bindings, probes, issues, old = [], [], [], []
    candidate, sealed = None, None
    try:
        sources = Sources(root)
        intake, catalog = sources.catalog()
        controls = read_control(sources)
        archived, holdings, ready, fixtures = controls
        for item in csv_rows(sources.read(SOURCE_ISSUES)):
            if item["kind"] == "source":
                issues.append({field:item[field] for field in ISSUES})
        adapter = sources.adapter()
        with TemporaryDirectory(prefix="r28-sol1-intake-") as directory:
            for signal in catalog.calendar:
                for model in MODELS:
                    key = model, signal
                    saved = signal in SHORT
                    scope = "NOMINAL" if saved else "SYNTHETIC_ISOLATED"
                    try:
                        if saved:
                            decision, inv, pin = archived_input(sources, intake, catalog, archived, holdings, key)
                        else:
                            decision, inv, pin = synthetic_input(sources, intake, catalog, fixtures[key])
                        bound = bind_decision(root, decision, inv, pin)
                    except (ValueError, KeyError, TypeError, OSError, ArithmeticError, csv.Error) as err:
                        issue(issues, "связать состояние", err, key)
                        bindings.append(dict(model=model, signal=signal, scope=scope,
                                             binding=issues[-1]["status"], prepare_r27="NOT_RUN",
                                             evidence=ready[key]["evidence"], convergence="NOT_RUN"))
                        continue
                    status = "NOT_RUN"
                    if saved:
                        old.append((decision, bound))
                    elif model == "M":
                        try:
                            launch = adapter.prepare(root, bound, Path(directory) / "_".join(key))
                            require(launch.positions == len(decision.holdings) and len(launch.cases) == 4,
                                    key, "подготовленный вход R27 потерял позицию или представление")
                            status = "PASS"
                            if candidate is None:
                                candidate = decision, inv, pin, fixtures[key]["security_id"]
                        except (ValueError, KeyError, TypeError, OSError, ArithmeticError, csv.Error) as err:
                            issue(issues, "подготовить M в R27", err, key)
                            status = issues[-1]["status"]
                    bindings.append(binding_row(bound, decision, pin, ready[key]["evidence"], status))
        nominal = csv_rows(sources.read(f"{PILOT}/prefix/state.csv"))
        compare((decision.state for decision, _ in old), nominal, STATE_KEY, STATE_AMOUNTS)
        sealed = build(sources, old)
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError, csv.Error) as err:
        issue(issues, "сверить состояния и закрепить поданные пакеты", err)
    if candidate is not None:
        probes = probe_rows(sources, candidate, issues)
    return bindings, probes, issues, sealed


def classify(labels):
    labels = set(labels)
    return "STOP" if "STOP" in labels else ("UNKNOWN" if "UNKNOWN" in labels else "PASS")


def output_table(rows, fields):
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode()


def emit(out, bindings, probes, issues, sealed):
    tables = {"bindings.csv": output_table(bindings, BINDINGS), "probes.csv": output_table(probes, PROBES)}
    n = sum(row["binding"] == "PASS" for row in bindings)
    m = sum(row["prepare_r27"] == "PASS" for row in bindings)
    p = sum(row["match"] for row in probes)
    if not any(row["kind"] == "module" for row in issues) and (n != 36 or m != 10 or p != 4 or sealed is None):
        issue(issues, "сверить покрытие", Refusal("STOP", ("coverage",), "неполная проверка"))
    tables["issues.csv"] = output_table(issues, ISSUES)
    if sealed is not None:
        tables["orders.csv"], tables["packets.csv"] = sealed.orders, sealed.packets
        tables["commitments.sha256"] = (f"{sealed.orders_sha256}  orders.csv\n{sealed.packets_sha256}  packets.csv\n").encode()
    for name, raw in tables.items():
        (out / name).write_bytes(raw)
    report = dict(status=classify(r["status"] for r in issues if r["kind"] == "module"),
                  source_status=classify(r["status"] for r in issues if r["kind"] == "source"),
                  python=platform.python_version(), bindings=n, preparations_m=m, probes=p,
                  archived_targets=len(sealed.rows) if sealed else 0, nonzero_orders=64 if sealed else 0,
                  packages=6 if sealed else 0, searches=0, new_decisions=0, fills=0,
                  output_sha256={name:digest(raw) for name,raw in tables.items()})
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{report['status']} Sol 1: {n} bindings, {m} prepared M, {report['nonzero_orders']} orders, source {report['source_status']}")
    return int(report["status"] != "PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        args.out.mkdir()
        return emit(args.out, *collect(args.root))
    except OSError as err:
        print(f"STOP: {err.strerror}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
