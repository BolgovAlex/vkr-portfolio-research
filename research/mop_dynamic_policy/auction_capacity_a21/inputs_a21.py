"""Проверка закрепленных входов и датированных связей A21."""
from datetime import datetime
import csv
from decimal import Decimal
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parent
HQ_FROZEN = "bbe7019b8b85d0a5bf98dbbb35c58b1c4f1957de"
BPS = (1, 10)


def need(test, message):
    if not test:
        raise ValueError(message)


def digest(value):
    return sha256(value).hexdigest()


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"), newline="")))


def as_json(data):
    return json.loads(data, parse_float=Decimal)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def unique(rows, key, name):
    result = {}
    for row in rows:
        identity = key(row)
        need(identity not in result, f"{name}: повтор ключа {identity}")
        result[identity] = row
    return result


def read_inputs(base, hq):
    pins = json.loads((ROOT / "inputs.json").read_bytes())
    raw = {}
    revs = {group: entry["rev"] for group, entry in pins.items()}
    for group, repository in (("base", base), ("hq", hq), ("a20", hq)):
        # Публичная копия трех таблиц A20 сохраняет исходные blob и SHA-256
        revision = "36019eb04f0d74e5935959a3b6f7a913c38ab94e" if group == "a20" else revs[group]
        if group != "base":
            git(repository, "merge-base", "--is-ancestor", revs["base"], revision)
        for key, pin in pins[group]["files"].items():
            spec = f"{revision}:{pin['path']}"
            need(git(repository, "rev-parse", spec).strip().decode() == pin["git_blob"], f"{key}: Git blob")
            value = git(repository, "show", spec)
            need(digest(value) == pin["sha256"], f"{key}: SHA-256")
            raw[key] = value
    for name in ("limits", "hq_capacity", "hq_sales"):
        pin = pins["hq"]["files"][name]
        blob = git(hq, "rev-parse", f"{HQ_FROZEN}:{pin['path']}").strip().decode()
        need(blob == pin["git_blob"], f"{name}: закрепленный штабной результат")
    manifest = json.loads(raw["hq_inputs"])
    need(manifest["base"] == revs["base"] and manifest["a20"] == revs["a20"], "Штабные ревизии")
    need(manifest["limits_sha256"] == digest(raw["limits"]), "SHA-256 среза A20")
    for group, mapping in (
        ("base", {"na20": "nominal", "sli20": "alternative", "execution": "execution",
                  "a_res": "order2021", "ses": "sessions"}),
        ("a20", {"dates": "a20_dates", "lag_2020": "a20_2020", "lag_2021": "a20_2021"}),
    ):
        for source, target in mapping.items():
            pin = manifest["inputs" if group == "base" else "a20_tables"][source]
            need(all(pins[group]["files"][target][k] == pin[k] for k in ("path", "sha256")),
                 f"{target}: штабной манифест")
    return raw, revs


def timestamp(text):
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    need(value.utcoffset() is not None, "Метка времени без часового пояса")
    return value


def calendar(raw):
    sessions = unique(
        (x for x in csv_rows(raw) if "2019-12-01" <= x["session_date"] <= "2021-12-31"),
        lambda x: x["session_date"], "Сессии",
    )
    days = sorted(sessions)
    signals = {
        day: (days[i - 1], sessions[day]["monthly_signal_at_utc"], days[i + 1])
        for i, day in enumerate(days[1:-1], 1) if sessions[day]["monthly_signal_at_utc"]
    }
    return sessions, signals


def auction_status(row, report, clock):
    key = row["signal"], row["security_id"]
    fields = ("lag", "signal", "signal_at_utc", "planned_session", "ftp_mdtm_utc")
    need((row["lag"], row["signal_at_utc"], row["planned_session"]) == clock, f"{key}: сессии")
    need(row["lag"] < row["signal"] < row["planned_session"], f"{key}: будущий ранний объем")
    need(all(row[k] == report[k] for k in fields) and row["source_sha256"] == report["sha256"]
         and report["file_date"] == row["lag"], f"{key}: датировка отчета")
    need(not row["first_publication_utc"] and not report["first_publication_utc"], f"{key}: документация публикации")
    if row["volume_status"] != "Q_positive":
        need(row["next_session_assumption"] == "not_applicable", f"{key}: статус непригодного объема")
        need(not row["nasdaq_q_closing_shares"], f"{key}: подстановка объема при пропуске")
        return row["volume_status"], None
    symbols = [row[name] for name in ("earlier_symbol", "signal_symbol", "execution_symbol")]
    need(all(symbols) and len(set(symbols)) == 1 and row["reported_listing_market"] == "Q"
         and row["identity_status"] == "s04_three_point_model_consistent"
         and row["share_basis_status"] == "s04_factor_one_no_recorded_change"
         and Decimal(row["basis_factor_on_lag"]) == 1, f"{key}: идентичность и шкала Q")
    volume = int(row["nasdaq_q_closing_shares"])
    need(volume > 0, f"{key}: Q_positive без положительного объема")
    if timestamp(row["ftp_mdtm_utc"]) > timestamp(row["signal_at_utc"]):
        need(row["next_session_assumption"] == "blocked_current_version_after_signal"
             and row["strict_availability"] == "unknown_current_version_modified_after_signal", f"{key}: поздняя версия")
        return "Q_late", None
    need(row["next_session_assumption"] == "assumed_next_session_not_proven"
         and row["strict_availability"] == "unknown_first_publication_and_version", f"{key}: статус допущения")
    return "Q_conditional", volume


def a20_lookup(raw, signals):
    reports = unique(csv_rows(raw["a20_dates"]), lambda x: x["lag"], "Даты A20")
    archive = {
        (x["signal"], x["security_id"]): (year, x)
        for year in ("2020", "2021")
        for x in unique(csv_rows(raw[f"a20_{year}"]), lambda r: (r["signal"], r["security_id"]), year).values()
    }
    reference = unique(csv_rows(raw["limits"]), lambda x: (x["signal"], x["security_id"]), "Срез A20")
    need(len(reports) == 24 and len(archive) == len(reference) == 369
         and archive.keys() == reference.keys(), "Ключи передачи A20")
    checked = {}
    for key, x in reference.items():
        year, row = archive[key]
        status, volume = auction_status(row, reports[row["lag"]], signals[row["signal"]])
        need(x["year"] == year == row["planned_session"][:4]
             and x["status"] == status and x["scope"] == row["scope"]
             and x["prior_symbol"] == row["earlier_symbol"] and x["report_sha256"] == row["source_sha256"]
             and (x["lag"], x["execution"]) == (row["lag"], row["planned_session"]), f"{key}: срез штаба")
        for bp in BPS:
            expected = "" if volume is None else str(volume * bp // 10000)
            need(x[f"cap_{bp}bp"] == expected, f"{key}: целый потолок  A20 {bp}")
        checked[key] = {
            **x, "volume": volume, "strict_availability": row["strict_availability"],
            "statement_version_utc": row["ftp_mdtm_utc"], "identity_status": row["identity_status"],
            "missing_reason": row["missing_reason"], "reported_listing_market": row["reported_listing_market"],
        }
    need(sum(x["status"] == "Q_late" for x in checked.values()) == 4, "Четыре поздних Q")
    need(sum(x["status"] == "unknown_missing_prior_symbol" for x in checked.values()) == 2, "Две неизвестные связи")
    return checked
