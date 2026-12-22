"""Проверить 12 входов M до поиска и два сохраненных доказательства R25"""

import argparse
import csv
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from adapter import SHORT, STATE_FILES, PinnedPacket, Refusal, Sources, digest, prepare, require, verify
from fixtures import FE, PFE, csv_bytes, make_fixture, pin_fixture, rows


PILOT = "research/hq_reviews/r25/pilot/nominal"
CONTROL = "research/hq_reviews/r27/inputs/decisions.csv"
SOURCE_ISSUES = "research/hq_reviews/r26/results/sol_1/output/issues.csv"
READINESS = (
    "model", "signal", "execution", "method", "example", "prepare", "search", "verify",
    "positions", "representations", "certificates", "targets", "forecast_sha256",
    "packet_sha256", "inventory_sha256", "separate_sha256", "once_sha256", "reason",
)
PROBES = ("name", "model", "signal", "expected", "observed", "positions", "key", "reason", "match")
ISSUES = ("kind", "model", "signal", "key", "action", "status", "reason")
TARGETS = ("model", "signal", "security_id", "rule_status", "target_shares")


def issue(issues, kind, signal, action, error):
    status = getattr(error, "status", "STOP")
    key = getattr(error, "key", ("M", signal))
    reason = error.strerror if isinstance(error, OSError) else str(error)
    issues.append(dict(kind=kind, model="M", signal=signal, key="/".join(map(str, key)),
                       action=action, status=status, reason=reason))


def compare_short(sources, signal, launch, target_file):
    label = f"M_{signal}"
    ref = sources.read(f"{PILOT}/decisions/{label}/targets.csv")
    actual = target_file.read_bytes()
    require(actual == ref, ("M", signal), "вычисленные цели отличаются от сохраненных")
    controls = [row for row in rows(sources.read(CONTROL)) if (row["model"], row["signal"]) == ("M", signal)]
    state, = rows((launch.cwd / "input/state.csv").read_bytes())
    require(len(controls) == 1, ("M", signal), "нет единственной сводки штаба")
    saved = controls[0]
    require(saved["intake"] == "PASS" and int(saved["positions"]) == launch.positions
            and all(Fraction(saved[field]) == Fraction(state[field]) for field in ("nav_usd", "settled_usd", "rights_usd")),
            ("M", signal), "состояние отличается от сводки штаба")
    return rows(actual)


def one_signal(sources, catalog, signal, work, issues):
    key = "M", signal
    short = signal in SHORT
    row = dict(model="M", signal=signal, execution=catalog.calendar[signal], method="history",
               example="nominal" if short else "synthetic_cash", search="NOT_RUN", verify="NOT_RUN",
               positions=0, representations=0, certificates=0, targets=0)
    try:
        forecast = catalog.forecast(*key)
        packet = catalog.nominal(forecast) if short else make_fixture(sources, catalog, forecast)
        launch = prepare(sources.root, packet, work / "prepared")
    except (ValueError, KeyError, TypeError, OSError, csv.Error) as err:
        issue(issues, "module", signal, "подготовить вход", err)
        row.update(prepare=issues[-1]["status"], reason=issues[-1]["reason"])
        return row, []

    row.update(prepare="PASS", positions=launch.positions, representations=len(launch.cases),
               forecast_sha256=launch.input_sha256["forecast.json"],
               packet_sha256=digest(packet.lock if short else packet.packet.lock),
               inventory_sha256=packet.inventory_sha256 if not short else "",
               separate_sha256=launch.matrix_sha256["separate"], once_sha256=launch.matrix_sha256["once"])
    evidence = work / "certificate.json"
    targets = work / "verified"
    try:
        if short:
            path = f"{PILOT}/decisions/M_{signal}/certificates.json"
            evidence.write_bytes(sources.read(path))
        proof = verify(sources.root, packet, evidence, targets)
        require(short, key, "без свидетельства появились цели")
        observed = compare_short(sources, signal, launch, targets / "targets.csv")
    except (ValueError, KeyError, TypeError, OSError, csv.Error) as err:
        missing = (not short and isinstance(err, Refusal) and err.status == "UNKNOWN"
                   and str(err) == "нет certificates.json" and not targets.exists())
        issue(issues, "evidence" if missing else "module", signal, "проверить свидетельство", err)
        row.update(verify=issues[-1]["status"], reason=issues[-1]["reason"])
        return row, []
    row.update(verify="PASS", certificates=proof["certificates"], targets=len(observed))
    return row, observed


def scenario_probes(sources, catalog, work, issues):
    signal = "2020-02-28"
    forecast = catalog.forecast("M", signal)
    base = make_fixture(sources, catalog, forecast)
    files = {name:base.packet.files[name] for name in STATE_FILES}
    marks, *body = files["marks.csv"].splitlines()
    body[0], body[1] = body[1], body[0]
    shuffled = pin_fixture(catalog, forecast, {**files, "marks.csv": b"\n".join((marks, *body)) + b"\n"})

    state_raw = files["state.csv"].replace(b",100000,100000,", b",100000.01,100000.01,")
    require(state_raw != files["state.csv"], ("M", signal), "подмена кассы не затронула снимок")
    resealed = pin_fixture(catalog, forecast, {**files, "state.csv": state_raw})
    forgery = PinnedPacket(resealed.packet, base.inventory, base.inventory_sha256)
    probes = (
        ("positive_exit", "PASS", signal, lambda: make_fixture(sources, catalog, forecast, security_id=FE, quantity=7)),
        ("permuted_issues", "STOP", signal, lambda: shuffled),
        ("replaced_inventory", "STOP", signal, lambda: forgery),
        ("missing_inventory_pin", "UNKNOWN", signal, lambda: base.packet),
        ("positive_pfe", "UNKNOWN", "2020-11-30",
         lambda: make_fixture(sources, catalog, catalog.forecast("M", "2020-11-30"), security_id=PFE, quantity=7)),
    )
    output = []
    for name, expected, date, packet in probes:
        key, reason, positions = ("M", date), "", 0
        try:
            launch = prepare(sources.root, packet(), work / name)
            status, positions = "PASS", launch.positions
            if name == "positive_exit":
                used = rows((launch.cwd / "input/holdings.csv").read_bytes())
                require(positions == 17 and used[-1]["security_id"] == FE and used[-1]["held_shares"] == "7",
                        (*key, FE), "неактивный остаток потерян")
        except Refusal as err:
            status, key, reason = err.status, err.key, str(err)
        same = expected == status
        if not same:
            issue(issues, "module", date, name, Refusal("STOP", key, f"ожидался {expected}, получен {status}"))
        output.append(dict(name=name, model="M", signal=date, expected=expected, observed=status,
                           positions=positions, key="/".join(map(str, key)), reason=reason, match=int(same)))
    return output


def classify(statuses):
    labels = set(statuses)
    return "STOP" if "STOP" in labels else ("UNKNOWN" if "UNKNOWN" in labels else "PASS")


def calculate(root):
    reports, target_rows, probe_rows, issues = [], [], [], []
    try:
        sources = Sources(root)
        catalog = sources.catalog()
        for item in rows(sources.read(SOURCE_ISSUES)):
            issues.append(dict(kind="source", model=item["model"], signal=item["signal"], key=item["input_key"],
                               action=item["action"], status=item["status"], reason=item["reason"]))
        with TemporaryDirectory(prefix="r27-sol1-") as directory:
            work = Path(directory)
            for signal in catalog.calendar:
                row, targets = one_signal(sources, catalog, signal, work / signal, issues)
                reports.append(row)
                target_rows.extend(targets)
            probe_rows = scenario_probes(sources, catalog, work, issues)
    except (ValueError, KeyError, TypeError, OSError, csv.Error) as err:
        issue(issues, "module", "", "собрать проверку роли", err)
    counts = dict(
        signals=len(reports), ready=sum(r["prepare"] == "PASS" for r in reports),
        archived_certificates=sum(r["certificates"] for r in reports), targets=len(target_rows),
        without_evidence=sum(r["example"] == "synthetic_cash" and r["verify"] == "UNKNOWN" for r in reports),
        probes=sum(r["match"] for r in probe_rows),
    )
    if not any(row["kind"] == "module" for row in issues) and tuple(counts.values()) != (12, 12, 8, 36, 10, 5):
        issue(issues, "module", "", "сверить покрытие", Refusal("STOP", ("coverage",), str(counts)))
    report = dict(status=classify(r["status"] for r in issues if r["kind"] == "module"),
                  source_status=classify(r["status"] for r in issues if r["kind"] == "source"),
                  python=platform.python_version(), **counts, searches=0, new_decisions=0, trades=0)
    return reports, target_rows, probe_rows, issues, report


def emit(out, readiness, targets, probes, issues, report):
    tables = (
        ("readiness.csv", READINESS, readiness), ("targets.csv", TARGETS, targets),
        ("probes.csv", PROBES, probes), ("issues.csv", ISSUES, issues),
    )
    result = {}
    for name, fields, rows_for_file in tables:
        data = csv_bytes(fields, rows_for_file)
        (out / name).write_bytes(data)
        result[name] = sha256(data).hexdigest()
    report["output_sha256"] = result
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{report['status']} Sol 1: {report['ready']} ready, {report['archived_certificates']} certificates, "
          f"{report['targets']} targets, {report['without_evidence']} without evidence, source {report['source_status']}")
    return int(report["status"] != "PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        args.out.mkdir()
        return emit(args.out, *calculate(args.root))
    except OSError as err:
        print(f"STOP: {err.strerror}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
