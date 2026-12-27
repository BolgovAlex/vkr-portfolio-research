import csv
from fractions import Fraction
from hashlib import sha256
from itertools import zip_longest
import json
import os

from adapter import CENT, MODELS, PATHS, canonical, empty_account


HEADERS = {
    "signals": ("model", "signal", "security_id", "held_shares", "mark_usd", "rule",
                "target", "raw", "sent", "limit_usd"),
    "submitted": ("model", "signal", "execution", "security_id", "held_at_signal",
                  "signed_order", "signal_mark_usd", "order_limit_usd"),
    "fills": ("model", "signal", "execution", "security_id", "archived_fill", "fill_price_usd", "commission_usd"),
    "daily": ("book", "date", "archive_settled_usd", "archive_unsettled_usd", "archive_rights_usd",
              "archive_equity_usd", "archive_nav_usd"),
}
CHECKS = {"rights": "date", "settlement": "date", "packets": "signal"}
BOUNDARY = {"signals": "signal", "submitted": "signal", "fills": "execution", "daily": "date", **CHECKS}
PRIORITY = ("rights", "fills", "settlement", "daily", "signals", "submitted", "packets")


def write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(value, out, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        out.write("\n")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_journal(path):
    with path.open(encoding="utf-8") as src:
        for line in src:
            yield json.loads(line)


def write_csv(path, fields, rows):
    with path.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def decimal_cents(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def account_row(account):
    stock = account["stock"]
    equity = sum(stock[i] * account["marks_cents"][i] * CENT for i in stock)
    amounts = {
        "settled": account["cash_micro"], "unsettled": sum(r["amount_micro"] for r in account["unsettled"]),
        "rights": sum(r["amount_micro"] for r in account["rights"]), "equity": equity, "nav": account["nav_micro"],
    }
    return {"book": account["model"], "date": account["date"],
            **{f"archive_{k}_usd": str(Fraction(v, 1_000_000)) for k, v in amounts.items()}}


def decision_rows(entry, tables, issues):
    model, signal = entry["model"], entry["date"]
    account, packet = entry["request"]["account"], entry["packet"]
    orders = {r["security_id"]: r for r in packet["orders"]}
    marks = account["marks_cents"] | entry["response"].get("marks_cents", {})
    for security, target in sorted(packet["targets"].items()):
        mark = marks.get(security)
        if mark is None:
            issues.append({"key": f"{entry['path']}/{model}/{signal}/marks_cents/{security}",
                           "reason": "Отметка сигнала отсутствует в ответе решения"})
        mark_usd = "" if mark is None else decimal_cents(mark)
        held = account["stock"].get(security, 0)
        order = orders.get(security)
        sent = order["change"] if order is not None else 0
        limit_usd = decimal_cents(order["limit_cents"]) if order is not None else ""
        key = {"model": model, "signal": signal, "security_id": security}
        tables["signals"].append({**key, "held_shares": held, "mark_usd": mark_usd,
                                  "rule": target["rule"], "target": target["shares"],
                                  "raw": target["shares"] - held, "sent": sent, "limit_usd": limit_usd})
        if order is not None:
            tables["submitted"].append({**key, "execution": entry["next_session"], "held_at_signal": held,
                                        "signed_order": sent, "signal_mark_usd": mark_usd,
                                        "order_limit_usd": limit_usd})


def session_rows(entry, tables, sidecars):
    answer, request = entry["response"], entry["request"]
    model, date = entry["model"], entry["date"]
    account = answer["advance"]["account"]
    fill_rows = sorted(answer["market"]["fills"], key=lambda r: r["security_id"])
    for row in fill_rows:
        tables["fills"].append({"model": model, "signal": request["signal"], "execution": date,
                                "security_id": row["security_id"], "archived_fill": row["filled"],
                                "fill_price_usd": str(Fraction(row["price_cents"], 100)),
                                "commission_usd": str(Fraction(row["fee_micro"], 1_000_000))})
    tables["daily"].append(account_row(account))
    guard = {"model": model, "date": date}
    income = answer["income"]
    sort_key = lambda row: (row["security_id"], row["origin"])
    sidecars["rights"].append({**guard,
        **{name: sorted(income[name], key=sort_key) for name in ("earned", "paid", "rights")}})
    sidecars["settlement"].append({
        **guard, "pending": sorted(account["unsettled"], key=sort_key),
        "released": sorted((r for r in request["account"]["unsettled"] if r["release"] == date), key=sort_key),
        "sales": [r for r in fill_rows if r["filled"] < 0],
    })


class Journal:
    def __init__(self, folder, path):
        if path not in PATHS:
            raise ValueError("Неизвестный проход")
        self.folder, self.path = folder, path
        folder.mkdir(parents=True, exist_ok=False)
        self.file = folder / "journal.jsonl"

    def __call__(self, row):
        if row["path"] != self.path:
            raise ValueError("Запись чужого прохода")
        with self.file.open("a", encoding="utf-8", newline="\n") as out:
            out.write(canonical(row) + "\n")
            out.flush()
            os.fsync(out.fileno())

    def finish(self, result):
        tables = {m: {name: [] for name in HEADERS} for m in MODELS}
        sidecars = {name: [] for name in CHECKS}
        issues = []
        if result["first_signal"] is not None:
            for model in MODELS:
                tables[model]["daily"].append(account_row(empty_account(model, result["first_signal"])))
        for entry in read_journal(self.file):
            model, kind = entry["model"], entry["kind"]
            if kind == "decision":
                decision_rows(entry, tables[model], issues)
                sidecars["packets"].append({"model": model, "signal": entry["date"],
                                            "sha256": entry["packet_sha256"]})
            elif kind == "session" and entry["date"] <= result["last_common"]:
                session_rows(entry, tables[model], sidecars)
        for model in MODELS:
            (self.folder / model).mkdir()
            for name, fields in HEADERS.items():
                write_csv(self.folder / model / (name + ".csv"), fields, tables[model][name])
        for name, rows in sidecars.items():
            write_json(self.folder / (name + ".json"), rows)
        files = sorted(f for f in self.folder.rglob("*") if f.is_file())
        write_json(self.folder / "status.json", {**result, "path": self.path,
                   "canonical_status": "UNKNOWN" if issues else result["status"],
                   "canonical_issues": issues, "files_sha256": {
                       f.relative_to(self.folder).as_posix(): sha256(f.read_bytes()).hexdigest() for f in files}})


def table_rows(path, fields):
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        if tuple(reader.fieldnames or ()) != fields:
            raise ValueError(f"{path.name}: заголовок расходится с R25")
        rows = list(reader)
    if any(None in row or None in row.values() for row in rows):
        raise ValueError(f"{path.name}: неполная строка")
    return rows


def first_row(left, right, field):
    for number, (a, b) in enumerate(zip_longest(left, right), start=1):
        if a != b:
            row = min((entry for entry in (a, b) if entry is not None), key=lambda r: r[field])
            return {"date": row[field], "model": row.get("model", row.get("book")),
                    "row": number, "nominal": a, "zero": b}
    return None


def compare_paths(nominal, zero):
    """Сравнивает готовые каталоги, не передавая состояние между проходами"""
    try:
        reports = [read_json(folder / "status.json") for folder in (nominal, zero)]
        for expected, report in zip(PATHS, reports, strict=True):
            if report["path"] != expected:
                raise ValueError("Передан отчет другого прохода")
            for status, issues in ((report["status"], report.get("issues", [])),
                                   (report["canonical_status"], report["canonical_issues"])):
                if status != "OK":
                    return {"status": status, "path": expected, "last_common": report["last_common"],
                            "issues": issues, "files_compared": 0}
        if reports[0]["scope"] != reports[1]["scope"]:
            raise ValueError("Разные типы эксперимента")
        differences = []
        files = {}
        for model in MODELS:
            for name, fields in HEADERS.items():
                rel = f"{model}/{name}.csv"
                a, b = nominal / rel, zero / rel
                diff = first_row(table_rows(a, fields), table_rows(b, fields), BOUNDARY[name])
                equal = a.read_bytes() == b.read_bytes()
                if not equal and diff is None:
                    diff = {"date": min(r["first_signal"] for r in reports), "model": model,
                            "reason": "Различается представление файла"}
                files[rel] = {"same_bytes": equal, "first_difference": diff}
                if diff is not None:
                    differences.append({**diff, "file": rel, "table": name})
        checks = {}
        for name, field in CHECKS.items():
            rel = name + ".json"
            diff = first_row(read_json(nominal / rel), read_json(zero / rel), field)
            checks[name] = {"equal": diff is None, "first_difference": diff}
            if diff is not None:
                differences.append({**diff, "file": rel, "table": name})
        first = min(differences, default=None,
                    key=lambda r: (r["date"], PRIORITY.index(r["table"]), MODELS.index(r["model"])))
        return {"status": "OK", "equal": not differences, "files_compared": len(files), "files": files,
                "checks": checks, "first_difference": first}
    except (OSError, KeyError, TypeError, ValueError) as error:
        return {"status": "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP",
                "files_compared": 0, "issues": [{"key": "comparison", "reason": str(error)}]}
