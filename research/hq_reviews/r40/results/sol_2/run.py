"""Сверка зафиксированных состояний, уведомлений FE и резерва до поступлений"""

import argparse
import csv
from dataclasses import dataclass
from fractions import Fraction
from math import floor
import json
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r34.results.sol_2 import inputs
from research.hq_reviews.r39.results.sol_2 import run as bridge


HERE = Path(__file__).resolve().parent
HQ = inputs.HQ
NEXT = inputs.R34 / "next.csv"
BEFORE = HQ / "r38/results/sol_1/output/issues.csv"
DIAGNOSTICS = HQ / "r39/attempt/result.json"
DECISION = HQ / "r39/inputs/decision.csv"
FE = HQ / "r40/inputs/fe.csv"
MODELS = inputs.MODELS
COUNTS = {"H": (20, 13), "B": (19, 14), "M": (20, 14)}
KEY = ("model", "signal", "security_id")
NOTICE_FIELDS = bridge.SCHEDULE_FIELDS | {"account_sha256", "queue_sha256"}
READINESS_FIELDS = (
    "model", "mode", "status", "nonzero", "reserve_usd", "unused_usd", "delta_today_usd", "delta_next_usd",
    "submission",
)


def _require(ok, reason):
    if not ok:
        raise bridge.Refusal(reason)


def _pins():
    return json.loads((HERE / "input_pins.json").read_bytes())


def _read(root, name):
    key = Path(name).as_posix()
    path = root / key
    if not path.is_file():
        raise bridge.Refusal(f"input_missing: {key}", bridge.UNKNOWN)
    raw = path.read_bytes()
    _require(not path.is_symlink() and inputs.digest(raw) == _pins()["files"][key], f"input_hash: {key}")
    return raw


def verify_inputs(root):
    for name in _pins()["files"]:
        _read(root, name)


def _rows(root, name):
    return inputs.csv_rows(_read(root, name))


def _index(rows, fields, label):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        _require(all(key) and key not in result, f"duplicate_or_empty_key: {label}")
        result[key] = row
    return result


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _shares(value):
    if type(value) is int:
        return value
    _require(isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value), "fractional_or_missing_shares")
    return int(value)


def _hash(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()
    return inputs.digest(raw)


@dataclass(frozen=True)
class Bound:
    notice: dict
    reference: dict
    state: ledger.State


@dataclass(frozen=True)
class Prepared:
    schedule: list[dict]
    strict: list[dict]
    expected_fe: dict
    boundary: list[dict]


def _snapshot(root, reference):
    model = reference["model"]
    account = _read(root, inputs.R34 / f"{model}.account.json")
    queue = _read(root, inputs.R34 / f"{model}.queue.json")
    _require(inputs.digest(account) == reference["account_sha256"]
             and inputs.digest(queue) == reference["queue_sha256"], f"checkpoint_hash: {model}")
    state = ledger.restore(json.loads(account), None, expected_sha256=reference["snapshot_sha256"])
    _require((state.model, state.as_of) == (model, inputs.SIGNAL), f"checkpoint_identity: {model}")
    return state


def _next(root):
    refs = _index(_rows(root, NEXT), ("model",), "next")
    _require(refs.keys() == {(model,) for model in MODELS}, "checkpoint_models")
    for slot, model in enumerate(MODELS, start=7):
        row = refs[model,]
        _require((row["signal"], row["slot"], row["authorization"], row["binding"])
                 == (inputs.SIGNAL, str(slot), "NOT_GRANTED", "PASS")
                 and all(_sha(row[key]) for key in ("account_sha256", "queue_sha256", "snapshot_sha256")),
                 f"checkpoint_reference: {model}")
    return refs


def build_notices(root):
    """Добавить хеши полной пары R34 к трем календарным строкам контроля R39"""
    root = Path(root)
    refs = _next(root)
    return [
        row | {key: refs[row["model"],][key] for key in ("account_sha256", "queue_sha256")}
        for row in bridge.build_schedule(root)
    ]


def _bind(root, notices):
    _require(isinstance(notices, list), "notice_shape")
    for row in notices:
        _require(isinstance(row, dict) and row.keys() == NOTICE_FIELDS
                 and all(isinstance(value, str) for value in row.values()), "notice_fields")
        _require(row["model"] in MODELS, "notice_model")
    by_model = _index(notices, ("model",), "notices")
    _require(by_model.keys() == {(model,) for model in MODELS}, "notice_coverage")
    refs = _next(root)
    for model in MODELS:
        row, expected = by_model[model,], refs[model,]
        for field in ("account_sha256", "queue_sha256"):
            _require(_sha(row[field]) and row[field] == expected[field], f"notice_{field}: {model}")
    return {model: Bound(by_model[model,], refs[model,], _snapshot(root, refs[model,])) for model in MODELS}


def _fe_rows(root, schedule, mode, expected):
    got = bridge.bridge(root, schedule, mode)
    _require(got == [expected[model, mode] for model in MODELS], f"fe_baseline_mismatch: {mode}")
    return got


def _reserve(bound, positions, changes, diagnostic, report, fe):
    state, model = bound.state, bound.state.model
    count, nonzero = COUNTS[model]
    initial = _index(positions, KEY, "before")
    delta = _index(changes, KEY, "decision")
    diag = _index(diagnostic["rows"], ("security_id",), "diagnostic")
    _require(len(initial) == len(delta) == len(diag) == count and initial.keys() == delta.keys()
             and {(key[2],) for key in initial} == diag.keys(), f"package_coverage: {model}")
    _require((diagnostic["model"], diagnostic["signal"], diagnostic["status"], diagnostic["submission"])
             == (model, inputs.SIGNAL, "PASS", "STOP")
             and report["status"] == "PASS" and _sha(report["targets_sha256"]), f"diagnostic_binding: {model}")

    holdings, reserve, observed_nonzero = {}, ledger.ZERO, 0
    for key in sorted(initial):
        row, action = initial[key], delta[key]
        sid = key[2]
        saved = diag[sid,]
        held, signed = _shares(row["shares"]), _shares(action["cash_limited_signed"])
        _require(key[:2] == (model, inputs.SIGNAL) and row["active"] in ("True", "False")
                 and held >= 0 and held + signed >= 0
                 and (row["active"] == "True" or held + signed == 0), f"position_or_exit: {model} {sid}")
        _require(signed == _shares(saved["cash_limited_signed"]), f"diagnostic_quantity: {model} {sid}")
        if held:
            holdings[sid] = held
        observed_nonzero += signed != 0
        if signed > 0:
            mark = ledger.money(row["mark_usd"])
            unit = Fraction(floor(105 * mark), 100) * (1 + ledger.RATE)
            _require(mark > 0 and unit > 0 and unit == ledger.money(saved["unit_with_fee_usd"]),
                     f"buy_limit_or_fee: {model} {sid}")
            reserve += signed * unit

    unused = state.cash - reserve
    _require(holdings == dict(state.positions) and observed_nonzero == nonzero, f"opening_positions: {model}")
    _require(unused >= 0 and (state.cash, reserve, unused) == tuple(
        ledger.money(diagnostic[field]) for field in ("settled_usd", "reserve_usd", "unused_usd")
    ), f"reserve_or_unused: {model}")
    digest = _hash(dict(
        checkpoint=bound.reference, notice=bound.notice, before=[initial[key] for key in sorted(initial)],
        decision=[delta[key] for key in sorted(delta)], diagnostic=diagnostic | {"rows": [diag[key] for key in sorted(diag)]},
        report=report, fe=fe,
    ))
    return dict(
        model=model, signal=state.as_of, session=bound.notice["session"], rows=count, nonzero=nonzero,
        cash_before_usd=ledger.text(state.cash), reserve_usd=ledger.text(reserve), unused_usd=ledger.text(unused),
        account_sha256=bound.reference["account_sha256"], queue_sha256=bound.reference["queue_sha256"],
        snapshot_sha256=bound.reference["snapshot_sha256"], verified_inputs_sha256=digest,
        targets_sha256=report["targets_sha256"], transition="STOP", submission="STOP",
        actual_credit=bound.notice["actual_credit"], actual_available=bound.notice["actual_available"],
    )


def _prepare(root, notices):
    bound = _bind(root, notices)
    schedule = [{key: value for key, value in bound[model].notice.items() if key in bridge.SCHEDULE_FIELDS}
                for model in MODELS]
    expected = _index(_rows(root, FE), ("model", "mode"), "fe baseline")
    _require(expected.keys() == {(model, mode) for model in MODELS for mode in bridge.MODES}, "fe_baseline_coverage")
    strict = _fe_rows(root, schedule, "STRICT", expected)

    # После приема всех уведомлений сверяем только исходные позиции и опубликованный резерв
    saved = json.loads(_read(root, DIAGNOSTICS))
    _require((saved["status"], saved["scope"], saved["submission"]) == ("PASS", "DECISION_ONLY", "STOP")
             and saved["reports"].keys() == saved["diagnostics"].keys() == set(MODELS), "diagnostic_scope")
    changes = _rows(root, DECISION)
    before = [row for row in _rows(root, BEFORE) if row["case"] == "BEFORE"]
    counts = sum(count for count, _ in COUNTS.values())
    _require(len(changes) == len(before) == counts, "decision_or_before_count")
    boundary = [
        _reserve(bound[model], [row for row in before if row["model"] == model],
                 [row for row in changes if row["model"] == model], saved["diagnostics"][model], saved["reports"][model],
                 [expected[model, mode] for mode in bridge.MODES])
        for model in MODELS
    ]
    return Prepared(schedule, strict, expected, boundary)


def _readiness(root, prepared, mode):
    checked = prepared.strict if mode == "STRICT" else _fe_rows(root, prepared.schedule, mode, prepared.expected_fe)
    rows = []
    for boundary, fe in zip(prepared.boundary, checked, strict=True):
        _require((fe["model"], fe["mode"]) == (boundary["model"], mode), "readiness_key")
        rows.append(dict(
            model=boundary["model"], mode=mode, status=fe["status"], nonzero=boundary["nonzero"],
            reserve_usd=boundary["reserve_usd"], unused_usd=boundary["unused_usd"],
            delta_today_usd=fe["spendable_delta_today_usd"], delta_next_usd=fe["spendable_delta_next_usd"],
            submission="STOP",
        ))
    return rows


def preflight(root, notices, mode):
    """Сверить полный срез, возвратить диагностику только после проверки трех книг"""
    _require(mode in bridge.MODES, "preflight_mode")
    root = Path(root)
    return _readiness(root, _prepare(root, notices), mode)


def _csv(path, rows, fields):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, output):
    verify_inputs(root)
    ready = _prepare(root, build_notices(root))
    result = [row for mode in bridge.MODES for row in _readiness(root, ready, mode)]
    output.mkdir(parents=True)
    _csv(output / "readiness.csv", result, READINESS_FIELDS)
    _csv(output / "boundary.csv", ready.boundary, tuple(ready.boundary[0]))
    (output / "output.sha256").write_text(
        "".join(f"{inputs.digest(path.read_bytes())}  {path.name}\n" for path in sorted(output.iterdir())),
        encoding="utf-8",
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = run(args.root.resolve(), args.output.resolve())
    print(f"PASS: {len(rows)} строк, 59 позиций, 41 изменение, подача STOP")
