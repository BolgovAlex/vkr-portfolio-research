"""Датированный вход и независимая сверка восстановленных книг."""

from collections import Counter
import csv
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory

from api import END, MODELS, START, account, indexed, integer, iso_day


DOCUMENTED = "documented"
RECORDED = "recorded"
VERSIONS = (DOCUMENTED, RECORDED)
FOCUS = ("2020-03-02", "2020-10-08", "2020-10-30", "2020-11-02", "2020-11-30", "2020-12-30")
PREFIXES = ("2020-10-30", "2020-11-30")
COMMON_FILES = {"calendar": "date", "transfers": "date", "marks": "date"}
VERSION_FILES = {DOCUMENTED: {"accruals": "origin", "settlements": "date"}, RECORDED: {"entries": "date"}}
ORDERED_DATE = {"calendar", "transfers", "marks", "entries"}
CONTROL_FIELDS = {
    "stock_micro": "stock_micro", "rights_micro": "known_rights_micro", "earned_micro": "known_earned_micro",
    "paid_micro": "known_paid_micro", "nav_micro": "nav_micro", "cash_micro": "known_cash_micro",
    "pending_micro": "pending_micro", "price_micro": "price_micro", "cost_micro": "cost_micro",
    "turnover_micro": "turnover_micro",
}


def load_income():
    filename = Path(__file__).resolve().parents[2] / "income.py"
    spec = importlib.util.spec_from_file_location("r121_sol2_income", filename)
    if spec is None or spec.loader is None:
        raise ImportError(filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read(shared, name):
    with (shared / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def slice_rows(shared, name, model, asof, day_field):
    rows = []
    with (shared / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader)
        day_index, model_index = header.index(day_field), header.index("model")
        for raw in reader:
            day = raw[day_index]
            if day > asof and name in ORDERED_DATE:
                break
            if raw[model_index] == model and day <= asof:
                rows.append(dict(zip(header, raw, strict=True)))
    return header, rows


def replay(shared, model, asof, mode, income):
    iso_day(asof, "asof")
    if mode not in VERSIONS or model not in MODELS or not START <= asof <= END:
        raise ValueError(f"Недоступная книга, дата или версия: {(model, asof, mode)}")
    fields = COMMON_FILES | VERSION_FILES[mode]
    tapes = {name: slice_rows(shared, name, model, asof, time)[1] for name, time in fields.items()}
    if mode == DOCUMENTED:
        flows, keys = income.documented(tapes["calendar"], tapes["accruals"], tapes["settlements"], read(shared, "patches"))
    else:
        flows, keys = income.recorded(tapes["calendar"], tapes["entries"]), []
    states = account(tapes["calendar"], tapes["transfers"], tapes["marks"], flows)
    return states, keys, tapes["transfers"]


def accounting_controls(states, raw):
    actual = {(row["model"], row["date"]): row for model in MODELS for row in states[RECORDED, model]}
    saved = indexed(raw, ("model", "date"), "controls")
    if set(saved) != set(actual):
        raise ValueError("controls: календарь состояний не совпал с описью")
    daily, totals = [], Counter()
    for model, day in sorted(saved):
        expected, row = saved[model, day], actual[model, day]
        result = dict(model=model, date=day)
        for field, computed in CONTROL_FIELDS.items():
            value = expected[field]
            if value in ("", "UNKNOWN"):
                status = "REFERENCE_UNKNOWN"
            elif row[computed] is None:
                status = "ACCOUNT_UNKNOWN"
            elif integer(value, f"controls {field}", signed=True) != row[computed]:
                status = "MISMATCH"
            else:
                status = "MATCH"
            totals[field, status] += 1
            result[field] = status
        daily.append(result)
    summary = [dict(field=field, match=totals[field, "MATCH"], reference_unknown=totals[field, "REFERENCE_UNKNOWN"],
                    account_unknown=totals[field, "ACCOUNT_UNKNOWN"], mismatch=totals[field, "MISMATCH"])
               for field in CONTROL_FIELDS]
    return daily, summary


def lot_checks(states, raw):
    expected = indexed(raw, ("model", "date", "issue"), "lot_controls")
    derived = {}
    for model in MODELS:
        for row in states[RECORDED, model]:
            prior, current = row["prior_positions"], row["positions"]
            for issue in prior.keys() | current.keys():
                derived[model, row["date"], issue] = prior.get(issue, 0), current.get(issue, 0)
    rows = []
    for model, day, issue in sorted(expected.keys() | derived.keys()):
        key = model, day, issue
        offer = expected.get(key)
        calculated = derived.get(key)
        if offer is None or calculated is None:
            status = "MISSING_CONTROL" if offer is None else "MISSING_POSITION"
        else:
            saved = integer(offer["prior"], "lot_controls"), integer(offer["current"], "lot_controls")
            status = "MATCH" if saved == calculated else "MISMATCH"
        rows.append(dict(model=model, date=day, issue=issue, status=status,
                         previous=calculated[0] if calculated is not None else None,
                         ending=calculated[1] if calculated is not None else None))
    return rows


def accrual_checks(states, accruals):
    index = indexed(accruals, ("model", "origin", "issue"), "accruals")
    result = []
    for mode in VERSIONS:
        by_day = {(model, row["date"]): row for model in MODELS for row in states[mode, model]}
        for model, origin, issue in sorted(index):
            row = by_day.get((model, origin))
            if row is None:
                raise ValueError(f"accruals: дата вне восстановленной книги {(model, origin, issue)}")
            prior = row["prior_positions"].get(issue, 0)
            raw = index[model, origin, issue]["prior"]
            expected = None if raw in ("", "UNKNOWN") else integer(raw, "accruals")
            status = "UNKNOWN" if expected is None else "MATCH" if prior == expected else "MISMATCH"
            result.append(dict(mode=mode, model=model, origin=origin, issue=issue,
                               incoming_shares=prior, source_shares=expected, status=status))
    return result


def write_input(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=header, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def physical_prefix_checks(shared, full, income):
    facts = []
    with TemporaryDirectory() as work:
        for mode in VERSIONS:
            for model in MODELS:
                for asof in PREFIXES:
                    projection = Path(work) / f"{mode}-{model}-{asof}"
                    projection.mkdir()
                    for name, time in (COMMON_FILES | VERSION_FILES[mode]).items():
                        header, rows = slice_rows(shared, name, model, asof, time)
                        write_input(projection / f"{name}.csv", header, rows)
                    if mode == DOCUMENTED:
                        (projection / "patches.csv").write_bytes((shared / "patches.csv").read_bytes())
                    reconstructed, _, moves = replay(projection, model, asof, mode, income)
                    physical_moves = read(projection, "transfers")
                    if physical_moves != moves or any(row["date"] > asof for row in physical_moves):
                        raise ValueError(f"transfers: физический срез содержит записи за {asof}")
                    expected = [row for row in full[mode, model] if row["date"] <= asof]
                    facts.append(dict(
                        mode=mode, model=model, asof=asof, snapshots=len(reconstructed),
                        transfer_rows=len(moves), last_transfer=max((row["date"] for row in moves), default=""),
                        transfer_rows_on_signal=sum(row["date"] == asof for row in moves),
                        status="MATCH" if reconstructed == expected else "MISMATCH",
                    ))
    return facts


def dated_comparison(states):
    matches = {}
    for model in MODELS:
        pairs = list(zip(states[DOCUMENTED, model], states[RECORDED, model], strict=True))
        first = next((rec["date"] for doc, rec in pairs if doc["known_cash_micro"] != rec["known_cash_micro"]), "")
        matches[model] = dict(
            first_rights_unknown=next((doc["date"] for doc, _ in pairs if doc["rights_unknown"]), ""),
            first_cash_unknown=next((doc["date"] for doc, _ in pairs if doc["cash_unknown"]), ""),
            rights_unknown_dates=sum(doc["rights_unknown"] for doc, _ in pairs),
            cash_unknown_dates=sum(doc["cash_unknown"] for doc, _ in pairs),
            first_cash_difference=first,
            cash_difference_at_first_micro=next((rec["known_cash_micro"] - doc["known_cash_micro"]
                                                for doc, rec in pairs if rec["date"] == first), None),
            same_holdings_dates=sum(doc["positions"] == rec["positions"] for doc, rec in pairs),
            same_pending_dates=sum(doc["pending_by_date"] == rec["pending_by_date"] for doc, rec in pairs),
        )
    return matches
