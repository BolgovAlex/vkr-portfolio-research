"""R121, авторские снимки состава из контрольных строк разработки"""

import csv
import hashlib
import importlib.util
import json
import sys
from collections import defaultdict
from fractions import Fraction as F
from pathlib import Path

BASE = "cc4eafe8986c973953b151d8acfbf084f313505e"
MANIFEST = "8bebaa81836b553326f1975d2bc6b7c0f6a8e17557ddad82605b719069809da5"
ROOT = Path("research/hq_reviews/r121")
ORIGIN = "2020-10-08"
ISSUE = "3"
FOCUS = ("2020-10-30", "2020-11-30")
WEIGHTS = ("stock_weight", "cash_weight", "pending_weight", "rights_weight")


def local(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name+".py"))
    if not spec or not spec.loader:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = local("api")


def read_tables(root):
    manifest = (root/ROOT/"astra.sha256").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != MANIFEST:
        raise ValueError("Изменена опись R121 Astra")
    hashes = {path: h for h, path in (line.split() for line in manifest.decode().splitlines())}
    tables = {}
    for name in ("calendar", "controls", "marks", "lot_controls", "batches", "entries"):
        path = ROOT/"shared"/(name+".csv")
        data = (root/path).read_bytes()
        if hashlib.sha256(data).hexdigest() != hashes[path.as_posix()]:
            raise ValueError(f"{name}: контрольная сумма")
        tables[name] = list(csv.DictReader(data.decode("utf-8").splitlines()))
    return tables


def prefix(tables, model, asof):
    """Физический срез до передачи одной книги, от пакета нужна только дата"""
    result = {}
    for name, rows in tables.items():
        if name == "batches":
            result[name] = [dict(model=model, date=r["signal"]) for r in rows
                            if r["model"] == model and r["signal"] <= asof]
        else:
            result[name] = [r for r in rows if r["model"] == model and r["date"] <= asof]
    return result


def group(rows, name, model, keys=()):
    grouped = defaultdict(list)
    seen = set()
    for r in rows:
        try:
            key = (r["date"], *(r[k] for k in keys))
        except KeyError as exc:
            raise ValueError(f"{name}: неполный ключ") from exc
        if r.get("model") != model or key in seen:
            raise ValueError(f"{name}: чужая книга или повтор {key}")
        seen.add(key)
        grouped[r["date"]].append(r)
    return grouped


def snapshots(tables, model):
    """Только режим архивных проводок, без новой траектории или вывода ставки"""
    dates = group(tables["calendar"], "calendar", model)
    controls = group(tables["controls"], "controls", model)
    lots = group(tables["lot_controls"], "lot_controls", model, ("issue",))
    marks = group(tables["marks"], "marks", model, ("issue",))
    signals = group(tables["batches"], "batches", model)
    entries = group(tables["entries"], "entries", model, ("issue", "origin", "kind"))
    if controls.keys() != dates.keys() or (lots.keys() | marks.keys() | signals.keys()
                                          | entries.keys()) - dates.keys():
        raise ValueError("calendar: даты входов не согласованы")
    earned_t = paid_t = prior_t = None
    for day in sorted(dates):
        c = controls[day][0]
        qty = {}
        for lot in lots[day]:
            current = int(lot["current"])
            if current:
                qty[lot["issue"]] = current
            if (day, lot["issue"]) == (ORIGIN, ISSUE):
                prior_t = int(lot["prior"])

        # Разбивка только архивного контроля по ключу, без чтения следующей даты
        for e in entries[day]:
            if (e["issue"], e["origin"]) != (ISSUE, ORIGIN):
                continue
            amount = int(e["amount_micro"])
            if e["kind"] == "earned" and day == ORIGIN and earned_t is None:
                if not prior_t or prior_t < 0 or amount <= 0:
                    raise ValueError("lot_controls/entries: нужен входящий лот и начисление T")
                earned_t = amount
            elif (e["kind"] == "paid" and earned_t is not None and paid_t is None
                  and amount == earned_t):
                paid_t = amount
            else:
                raise ValueError("entries: несовместимая проводка T")
        if day >= ORIGIN and earned_t is None:
            raise ValueError("entries: в архивной версии нет строки начисления T")

        state: dict = dict(model=model, date=day, positions=qty,
                     known_cash_micro=int(c["cash_micro"]), pending_micro=int(c["pending_micro"]),
                     known_rights_micro=int(c["rights_micro"]), stock_micro=int(c["stock_micro"]),
                     cash_unknown=False, rights_unknown=False, nav_micro=int(c["nav_micro"]))
        projected = None
        if earned_t is not None:
            # При исключении одной проводки убираем ее из того остатка, где она находится
            projected = dict(state, nav_micro=None, cash_unknown=paid_t is not None,
                             rights_unknown=True,
                             known_cash_micro=state["known_cash_micro"]-(paid_t or 0),
                             known_rights_micro=state["known_rights_micro"]-(earned_t if paid_t is None else 0))
        yield state, marks[day], day in signals, projected, prior_t


def components(state, result, signal, mode):
    known = sum(state[k] for k in ("stock_micro", "known_cash_micro", "pending_micro",
                                   "known_rights_micro"))
    key = f"{state['model']}|{ISSUE}|{ORIGIN}" if mode == "T_MASKED" else ""
    return dict(model=state["model"], date=state["date"], is_signal=signal, mode=mode,
                positions=len(state["positions"]), stock_micro=state["stock_micro"],
                known_cash_micro=state["known_cash_micro"], pending_micro=state["pending_micro"],
                known_rights_micro=state["known_rights_micro"], known_sum_micro=known,
                cash_unknown=state["cash_unknown"], rights_unknown=state["rights_unknown"],
                missing_key=key, status=result["status"], nav_micro=result["nav_micro"],
                **{k: result[k] for k in WEIGHTS})


def errors(state, result, signal):
    """Только диагностика знаменателя, за пределами входа к решению"""
    values = result["holdings_micro"]
    if not values:
        return []
    nav = result["nav_micro"]
    rights, pending = state["known_rights_micro"], state["pending_micro"]
    short = state["stock_micro"]+state["known_cash_micro"]
    largest = max(values.values())
    diff = F(largest*(rights+pending), nav*short)
    if diff != F(largest, short)-F(largest, nav):
        raise ValueError("Не сходится разность долей")
    return [dict(model=state["model"], date=state["date"], is_signal=signal,
                 issue=issue, quantity=state["positions"][issue], holding_micro=value,
                 nav_micro=nav, omitted_rights_micro=rights,
                 omitted_pending_micro=pending, weight=result["weights"][issue],
                 diagnostic_weight=F(value, short), error_bp=10000*diff,
                 rights_only_error_bp=F(10000*value*rights, nav*(nav-rights)),
                 pending_only_error_bp=F(10000*value*pending, nav*(nav-pending)),
                 stock_error_bp=10000*F(state["stock_micro"]*(rights+pending), nav*short))
            for issue, value in values.items() if not diff or value == largest]


def analyze(tables):
    states, lots, deviations, focus = [], [], [], []
    for model in ("H", "B", "M"):
        selected = prefix(tables, model, "2020-12-30")
        for state, marks, signal, projected, prior in snapshots(selected, model):
            full = api.basis(state, marks)
            row = components(state, full, signal, "RECORDED")
            states.append(row)
            deviations.extend(errors(state, full, signal))
            alternate = full
            if projected is not None:
                alternate = api.basis(projected, marks)
                other = components(projected, alternate, signal, "T_MASKED")
                if alternate["holdings_micro"] != full["holdings_micro"]:
                    raise ValueError("Изменение прав затронуло оценку лотов")
                states.append(other)
                if signal and state["date"] in FOCUS:
                    focus.append(dict(
                        model=model, date=state["date"], missing_key=other["missing_key"],
                        prior_on_origin=prior, held_t=state["positions"][ISSUE],
                        t_holding_micro=full["holdings_micro"][ISSUE],
                        positions=other["positions"], stock_micro=other["stock_micro"],
                        known_cash_micro=other["known_cash_micro"], pending_micro=other["pending_micro"],
                        known_rights_micro=other["known_rights_micro"], known_sum_micro=other["known_sum_micro"],
                        cash_unknown=other["cash_unknown"], rights_unknown=other["rights_unknown"],
                        masked_status=other["status"], masked_nav_micro=other["nav_micro"],
                        recorded_cash_micro=row["known_cash_micro"], recorded_rights_micro=row["known_rights_micro"],
                        recorded_nav_micro=row["nav_micro"], recorded_stock_weight=row["stock_weight"]))
            prices = {r["issue"]: r["close_cents"] for r in marks}
            for issue, value in full["holdings_micro"].items():
                lots.append(dict(model=model, date=state["date"], is_signal=signal,
                                 issue=issue, quantity=state["positions"][issue],
                                 close_cents=prices[issue], holding_micro=value,
                                 recorded_weight=full["weights"][issue],
                                 masked_weight=alternate["weights"][issue]))
    return dict(components=states, holdings=lots, normalization=deviations, focus=focus)


def maxima(rows):
    peak = max(r["error_bp"] for r in rows)
    return [r for r in rows if r["error_bp"] == peak]


def summary(data):
    recorded = [r for r in data["components"] if r["mode"] == "RECORDED"]
    masked = [r for r in data["components"] if r["mode"] == "T_MASKED"]
    signals = [r for r in recorded if r["is_signal"]]
    peaks = [r for r in data["normalization"] if r["is_signal"]]
    return dict(role="astra", revision=BASE, manifest_sha256=MANIFEST,
                scope="US_R68_CONTROL_SNAPSHOTS", recorded_states=len(recorded),
                recorded_ready=sum(r["status"] == "READY" for r in recorded),
                signals=len(signals), signal_holdings=sum(r["positions"] for r in signals),
                pending_dates=sum(r["pending_micro"] > 0 for r in recorded),
                pending_signals=sum(r["pending_micro"] > 0 for r in signals),
                rights_signals=sum(r["known_rights_micro"] > 0 for r in signals),
                masked_unknown=sum(r["status"] == "UNKNOWN" for r in masked),
                masked_unknown_signals=sum(r["is_signal"] and r["status"] == "UNKNOWN" for r in masked),
                peak_signal=maxima(peaks), peak_daily=maxima(data["normalization"]),
                peak_before_t=maxima([r for r in peaks if r["date"] < ORIGIN]),
                peak_signal_by_model={m: maxima([r for r in peaks if r["model"] == m]) for m in "HBM"},
                missing_t_nominal="UNKNOWN", use_partial_weights="STOP", optimizer_calls=0,
                evidence_scope="MODEL_ONLY", broad_market_25_years="UNKNOWN")


def emit(dest, data):
    dest.mkdir(parents=True, exist_ok=True)
    for name, rows in data.items():
        with (dest/(name+".csv")).open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: "UNKNOWN" if v is None else v for k, v in row.items()})
    result = summary(data)
    (dest/"summary.json").write_text(json.dumps(result, indent=2, sort_keys=True,
                                               default=str, ensure_ascii=False)+"\n", encoding="utf-8")
    (dest/"section.md").write_text(local("chapter").render(result, data["focus"]), encoding="utf-8")


if __name__ == "__main__":
    emit(Path(sys.argv[2]), analyze(read_tables(Path(sys.argv[1]))))
