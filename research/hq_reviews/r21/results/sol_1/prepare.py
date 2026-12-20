"""Подготовить раздельные входы двух сохраненных состояний M"""

import argparse
import csv
from datetime import datetime
from fractions import Fraction
import hashlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


MODEL = "M"
DAYS = ("2019-12-31", "2020-01-31")
R20 = "research/hq_reviews/r20"
MARKET = "research/hq_reviews/r21/market"
MANIFEST_SHA = "e741ec8d52cfdea4fa58bab275ee5c2afb8045614cec867debc22af67a2f0f7f"
SOURCES = ("balances.csv", "instruments.csv", "expected_daily.csv",
           "m_certificates.json", "markowitz_evidence.csv")
CASES = ("separate/exact", "separate/binary64", "once/exact", "once/binary64")
STATE_FIELDS = ("model", "signal", "nav_usd", "settled_usd", "unsettled_usd", "rights_usd")
HOLDING_FIELDS = ("model", "signal", "security_id", "held_shares", "mark_usd")
MARK_FIELDS = ("signal", "security_id", "active", "signal_at_utc", "mark_usd")
FORECAST_FIELDS = ("signal", "ids", "forecasts", "training_dates", "last_train_exit", "ranks",
                   "intervals", "weight")
FACE_LABELS = {"zero", "hold", "buy", "sell", "top_buy", "top_sell"}
EXIT = "fixed_zero_outside_universe"


class PrepareError(ValueError):
    pass


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise PrepareError(f"{status} {key}: {reason}")


def pinned(path, sha, key):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == sha, key, "не совпал SHA-256")
    return raw


def load_json(raw, key):
    def unique_pairs(pairs):
        obj = {}
        for field, value in pairs:
            require(field not in obj, key, f"повтор поля {field}")
            obj[field] = value
        return obj

    try:
        data = json.loads(raw, object_pairs_hook=unique_pairs)
    except (UnicodeError, json.JSONDecodeError) as err:
        raise PrepareError(f"STOP {key}: {err}") from None
    require(isinstance(data, dict), key, "ожидался JSON-объект")
    return data


def read_csv(raw, fields, source):
    reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
    header = next(reader, [])
    require(len(header) == len(set(header)) and set(fields).issubset(header), source,
            "неверный заголовок")
    columns = {field: header.index(field) for field in fields}
    for row in reader:
        require(len(row) == len(header), f"{source} строка {reader.line_num}", "число полей")
        yield {field: row[index] for field, index in columns.items()}


def index_records(rows, fields, source):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        require(all(key) and key not in result, f"{source} {key}", "пустой или повторный ключ")
        result[key] = row
    return result


def amount(value, key):
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError, TypeError):
        raise PrepareError(f"STOP {key}: нужно точное число") from None


def check_index(root, path, sha, key_field, entries):
    index = index_records(read_csv(pinned(root / path, sha, path), (key_field, "sha256"), path),
                          (key_field,), path)
    for name, digest in entries.items():
        require(index.get((name,), {}).get("sha256") == digest, f"{path} {name}",
                "опись не подтверждает хеш")


def load_sources(root):
    manifest = load_json(pinned(Path(__file__).with_name("manifest.json"), MANIFEST_SHA, "manifest.json"),
                         "manifest.json")
    pins = manifest["input_files_sha256"]
    source_paths = {name: f"{R20}/prefix/{name}" for name in SOURCES}
    market_paths = tuple(f"{day}/{name}" for day in DAYS for name in ("marks.csv", "forecast.json"))
    require(set(pins) == set(source_paths.values()) | {f"{MARKET}/{name}" for name in market_paths},
            "manifest.json", "неверный состав допустимых входов")
    for path, key, entries in (
        (f"{R20}/prefix_files.csv", "path", {name: pins[source_paths[name]] for name in SOURCES}),
        (f"{MARKET}/manifest.csv", "file", {name: pins[f"{MARKET}/{name}"] for name in market_paths}),
    ):
        check_index(root, path, manifest["common_files_sha256"][path], key, entries)
    sources = {name: pinned(root / path, pins[path], path) for name, path in source_paths.items()}
    return manifest, sources


def read_market(root, manifest, day):
    paths = {name: f"{MARKET}/{day}/{name}" for name in ("marks.csv", "forecast.json")}
    raw = {name: pinned(root / path, manifest["input_files_sha256"][path], (MODEL, day, path))
           for name, path in paths.items()}
    rows = read_csv(raw["marks.csv"], MARK_FIELDS, paths["marks.csv"])
    indexed = index_records(rows, ("signal", "security_id"), paths["marks.csv"])
    marks, active_ids = {}, []
    cutoff = datetime.fromisoformat(manifest["signals"][day])
    for (signal, sid), row in indexed.items():
        key = MODEL, day, sid
        try:
            stamp = datetime.fromisoformat(row["signal_at_utc"])
        except ValueError:
            raise PrepareError(f"STOP {key}: неверное время сигнальной отметки") from None
        require(signal == day and stamp == cutoff, key, "неверное время сигнальной отметки")
        require(row["active"] in {"0", "1"} and amount(row["mark_usd"], key) > 0,
                key, "неверная активность или отметка")
        marks[sid] = row
        if row["active"] == "1":
            active_ids.append(sid)
    forecast = load_json(raw["forecast.json"], (MODEL, day, "forecast.json"))
    require(set(FORECAST_FIELDS).issubset(forecast) and forecast["signal"] == day,
            (MODEL, day), "неверный ключ или поля прогноза")
    require(len(active_ids) == 16 and forecast["ids"] == active_ids and
            isinstance(forecast["forecasts"], dict) and "history" in forecast["forecasts"],
            (MODEL, day), "порядок активных выпусков или история прогноза")
    projection = {field: forecast[field] for field in FORECAST_FIELDS}
    projection["forecasts"] = {"history": forecast["forecasts"]["history"]}
    return marks, active_ids, projection


def select_day(raw, fields, name, model_key, date_key, day, keys):
    rows = (row for row in read_csv(raw, fields, name)
            if row[model_key] == MODEL and row[date_key] == day)
    return index_records(rows, keys, name)


def state_and_holdings(sources, day, marks, active):
    key = MODEL, day
    balance_fields = ("model", "signal", "nav_usd", "settled_usd")
    daily_fields = ("book", "date", "archive_nav_usd", "archive_settled_usd",
                    "archive_unsettled_usd", "archive_rights_usd", "archive_equity_usd")
    balances = select_day(sources["balances.csv"], balance_fields, "balances.csv", "model",
                          "signal", day, ("model", "signal"))
    daily = select_day(sources["expected_daily.csv"], daily_fields, "expected_daily.csv", "book",
                       "date", day, ("book", "date"))
    require(key in balances and key in daily, key, "нет независимого баланса или дневной строки")
    balance, snapshot = balances[key], daily[key]
    nav = amount(balance["nav_usd"], key)
    settled = amount(balance["settled_usd"], key)
    unsettled = amount(snapshot["archive_unsettled_usd"], key)
    rights = amount(snapshot["archive_rights_usd"], key)
    require(nav > 0 and min(settled, unsettled, rights) >= 0 and
            nav == amount(snapshot["archive_nav_usd"], key) and
            settled == amount(snapshot["archive_settled_usd"], key),
            key, "баланс и дневная строка не согласуются")

    instruments = select_day(sources["instruments.csv"], HOLDING_FIELDS, "instruments.csv",
                             "model", "signal", day, ("security_id",))
    ids = {sid for (sid,) in instruments}
    missing = active - ids
    require(not missing, (*key, min(missing, default="")), "пропущен активный выпуск в holdings")
    unmarked = ids - marks.keys()
    require(not unmarked, (*key, min(unmarked, default="")), "нет сигнальной отметки удержания")
    holdings, equity = [], Fraction(0)
    for sid in sorted(ids):
        row = instruments[(sid,)]
        issue = MODEL, day, sid
        shares = amount(row["held_shares"], issue)
        mark = amount(marks[sid]["mark_usd"], issue)
        require(shares.denominator == 1 and shares >= 0 and (sid in active or shares > 0), issue,
                "недопустимый остаток или пустой выход")
        require(mark == amount(row["mark_usd"], issue), issue, "отметки состояния и рынка различаются")
        equity += shares * mark
        holdings.append((*issue, shares.numerator, marks[sid]["mark_usd"]))
    require(equity == amount(snapshot["archive_equity_usd"], key) and
            nav == settled + unsettled + rights + equity, key, "NAV не сверяется с остатками")
    state = (*key, balance["nav_usd"], balance["settled_usd"],
             snapshot["archive_unsettled_usd"], snapshot["archive_rights_usd"])
    return state, holdings, ids


def faces_for_day(sources, day, active, holdings):
    key = MODEL, day
    certificates = load_json(sources["m_certificates.json"], "m_certificates.json")
    require(day in certificates, key, "нет меток грани", "UNKNOWN")
    certificate = certificates[day]
    require(isinstance(certificate, dict), key, "неполный объект меток грани", "UNKNOWN")
    face = certificate.get("fixed_archive_face")
    risky = certificate.get("archive_risky_face_active")
    conflicts = certificate.get("face_conflicts")
    require(isinstance(face, dict) and type(risky) is bool and isinstance(conflicts, dict),
            key, "неполный объект меток грани", "UNKNOWN")
    require(not conflicts, key, "конфликт меток грани")
    require(face.keys() == active and all(isinstance(label, str) and label in FACE_LABELS
                                         for label in face.values()),
            key, "метки активной грани не совпадают с составом")

    name = "markowitz_evidence.csv"
    fields = ("signal", "security_id", "interpolation", "current_representation", "face_label")
    evidence = (row for row in read_csv(sources[name], fields, name) if row["signal"] == day)
    indexed = index_records(evidence, ("interpolation", "current_representation", "security_id"),
                            f"{name} {key}")
    positions = {case: {} for case in CASES}
    for (interpolation, representation, sid), row in indexed.items():
        case = f"{interpolation}/{representation}"
        issue = MODEL, day, sid, case
        require(case in positions and sid in holdings, issue, "лишнее свидетельство")
        expected = face[sid] if sid in active else EXIT
        require(row["face_label"] == expected, issue, "метки источников противоречат друг другу")
        positions[case][sid] = row["face_label"]
    for case, labels in positions.items():
        missing = holdings - labels.keys()
        require(not missing, (MODEL, day, min(missing, default=""), case),
                "нет требуемой метки грани", "UNKNOWN")
    return {"model": MODEL, "signal": day, "risky_active": risky, "positions": positions}


def encode_csv(fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(fields)
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def encode_json(payload):
    return (json.dumps(payload, ensure_ascii=False, allow_nan=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode("utf-8")


def prepare_day(root, output, manifest, sources, day):
    marks, active_ids, forecast = read_market(root, manifest, day)
    active = set(active_ids)
    state, holdings, ids = state_and_holdings(sources, day, marks, active)
    faces = faces_for_day(sources, day, active, ids)
    files = {
        "state.csv": encode_csv(STATE_FIELDS, (state,)),
        "holdings.csv": encode_csv(HOLDING_FIELDS, holdings),
        "marks.csv": encode_csv(MARK_FIELDS, ([row[field] for field in MARK_FIELDS]
                                               for row in marks.values())),
        "forecast.json": encode_json(forecast),
        "faces.json": encode_json(faces),
    }
    with TemporaryDirectory(dir=output) as temp:
        directory = Path(temp) / day
        directory.mkdir()
        for name, raw in files.items():
            (directory / name).write_bytes(raw)
        directory.rename(output / day)
    print(f"PASS {MODEL} {day} active={len(active)} holdings={len(holdings)} files={len(files)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        manifest, sources = load_sources(args.root)
        args.output.mkdir()
    except PrepareError as err:
        print(err, file=sys.stderr)
        return 1
    except (OSError, ValueError, csv.Error) as err:
        print(f"STOP prepare: {err}", file=sys.stderr)
        return 1

    result = 0
    for day in DAYS:
        try:
            prepare_day(args.root, args.output, manifest, sources, day)
        except PrepareError as err:
            print(err, file=sys.stderr)
            result = 1
        except (OSError, ValueError, csv.Error) as err:
            print(f"STOP {(MODEL, day)}: {err}", file=sys.stderr)
            result = 1
    return result


if __name__ == "__main__":
    sys.exit(main())
