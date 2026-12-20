"""Проверка Git-входов A22 и сборка только количества из сохраненных заявок."""
import bisect
import csv
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parent
BOOKS = ("historical_standard", "boosted_standard", "boosted_risk_10bp", "markowitz_standard")
YEARS = {2019: ("2018-12-31", "2019-12-31"), 2020: ("2019-12-31", "2020-12-31")}
CASES = ((2019, "LNT", "CUSIP.018802108", 23), (2020, "EXPD", "CUSIP.302130109", 22))


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(value):
    return sha256(value).hexdigest()


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def csv_rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"), newline="")))


def as_json(raw):
    return json.loads(raw, parse_float=Decimal)


def unique(rows, key, label):
    result = {}
    for row in rows:
        k = key(row)
        need(k not in result, f"{label}: повтор {k}")
        result[k] = row
    return result


def whole(value, name):
    number = Decimal(str(value))
    need(number.is_finite() and number == number.to_integral_value(), f"{name}: нецелое количество")
    return int(number)


def read_inputs(repo):
    pins = json.loads((ROOT / "inputs.json").read_bytes())
    raw = {}
    for group in pins.values():
        for key, pin in group["files"].items():
            spec = f"{group['rev']}:{pin['path']}"
            need(git(repo, "rev-parse", spec).strip().decode() == pin["git_blob"], f"{key}: Git blob")
            value = git(repo, "show", spec)
            need(digest(value) == pin["sha256"], f"{key}: SHA-256")
            raw[key] = value
    support = json.loads(raw["support_pins"])
    for key in ("book2019", "book2020", "path", "events", "a19", "a19_queue", "a21"):
        pin = next(group["files"][key] for group in pins.values() if key in group["files"])
        need(support[pin["path"]] == pin["sha256"], f"{key}: фиксация входа штабом")
    return raw, {name: pin["rev"] for name, pin in pins.items()}


def calendar(raw):
    days = unique((x for x in csv_rows(raw) if "2018-12-01" <= x["session_date"] <= "2020-12-31"),
                  lambda r: r["session_date"], "Календарь сессий")
    sessions = sorted(days)
    signals = {
        day: (sessions[i - 1], days[day]["monthly_signal_at_utc"], sessions[i + 1])
        for i, day in enumerate(sessions[1:-1], 1) if days[day]["monthly_signal_at_utc"]
    }
    return sessions, signals


def delivery_timing(day, clearing, sessions):
    row = clearing.get(day)
    if row is None or row["standard_lag"] != "2" or not row["candidate_settlement_date"]:
        return None, None
    settlement = row["candidate_settlement_date"]
    k = bisect.bisect_right(sessions, settlement)
    opening = sessions[k] if k < len(sessions) else None
    need(day < settlement and (opening == row["candidate_first_open_with_proceeds"] or opening is None),
         f"{day}: переход расчетной даты в первое открытие")
    return settlement, opening


def as_volume(value):
    if value == "":
        return None
    number = int(value)
    need(number >= 0, "Отрицательный аукционный объем")
    return number


def utc(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    need(result.utcoffset() is not None, "Метка отчета без часового пояса")
    return result


def volumes_2019(raw, signals):
    table = unique(csv_rows(raw["a19"]), lambda r: (r["signal"], r["security_id"]), "A19")
    queue = unique(csv_rows(raw["a19_queue"]), lambda r: (r["signal"], r["security_id"]), "Очередь A19")
    need(len(table) == 218 and table.keys() == queue.keys(), "218 ключей A19")
    volumes = {}
    for key, x in table.items():
        calendar_key = x["lag"], x["signal_at_utc"], x["execution"]
        need(calendar_key == signals[x["signal"]] and all(queue[key][c] == x[c] for c in ("lag", "execution")),
             f"{key}: датировка A19")
        lag = None
        if x["next_session_assumption"] == "assumed_next_session_not_proven":
            need(x["volume_status"] == "Q_positive" and x["reported_listing_market"] == "Q"
                 and x["earlier_symbol"] and x["earlier_symbol"] == x["signal_symbol"] == x["execution_symbol"]
                 and not x["first_publication_utc"] and utc(x["ftp_mdtm_utc"]) <= utc(x["signal_at_utc"])
                 and Fraction(x["basis_factor_on_lag"]) == 1, f"{key}: ранний Q A19")
            lag = as_volume(x["nasdaq_q_closing_shares"])
            need(lag is not None and lag > 0, f"{key}: положительный объем A19")
        late = None
        if x["execution_reported_listing_diagnostic"] == "Q":
            need(x["execution_symbol"] and x["execution_symbol"] == x["signal_symbol"],
                 f"{key}: датированная связь исполнения A19")
            late = as_volume(x["execution_nasdaq_shares_diagnostic"])
            need(late is not None, f"{key}: отсутствующий объем Q исполнения A19")
        volumes[key] = {
            "lag": x["lag"], "execution": x["execution"], "symbol": x["execution_symbol"],
            "lag_volume": lag, "execution_volume": late,
            "lag_status": "Q_conditional" if lag is not None else x["volume_status"],
            "execution_status": "retrospective_Q" if late is not None else "no_admitted_auction_volume",
            "lag_report_sha256": x["source_sha256"], "execution_report_sha256": x["execution_file_sha256"],
        }
    need(sum(x["lag_volume"] is not None for x in volumes.values()) == 25, "25 ключей объема A19")
    return volumes


def a21_2020(raw, signals):
    data = as_json(raw["cross2020"])
    reports = unique(data["crossstats_files"], lambda r: r["date"], "Отчеты 2020")
    published = unique(csv_rows(raw["a21"]), lambda r: (r["book"], r["signal"], r["security_id"]), "A21")
    for key, row in published.items():
        _, signal, sid = key
        day = row["execution"]
        need((row["lag"], day) == (signals[signal][0], signals[signal][2]), f"{key}: календарь A21")
        before, after = as_volume(row["lag_volume"]), as_volume(row["execution_volume"])
        need((before is not None) == (row["lag_status"] == "Q_conditional")
             and (after is not None) == (row["execution_status"] == "retrospective_Q")
             and after == data["closing_cross_shares"][day].get(sid)
             and row["execution_report_sha256"] == reports[day]["sha256"], f"{key}: условие A21")
        row["lag_volume"], row["execution_volume"] = before, after
    need(len(published) == 597, "597 строк A21")
    return published


def archived_books(raw):
    books = {2019: as_json(raw["book2019"])["books"], 2020: as_json(raw["book2020"])["branches"]}
    books[2020]["boosted_risk_10bp"] = as_json(raw["alternative2020"])["branch"]
    return {year: {k: group[k] for k in BOOKS} for year, group in books.items()}


def archive_orders(books_by_year, volumes19, a21, signals, clearing, sessions):
    rows = []
    used_2019, used_2020 = set(), set()
    for year, books in books_by_year.items():
        origin, end = YEARS[year]
        for name, book in books.items():
            first = book["signals"][origin]["positions"]
            need(not first, f"{year}, {name}: ожидается исходная книга без акций")
            fills = unique(book["fills"], lambda r: (r[0], r[1]), f"{year} {name} исполнения")
            saved = sorted((day, sid, whole(f[2], sid)) for (day, sid), f in fills.items())
            positions = {}
            n = 0
            observed_fills = set()
            count = 0
            for signal, _, batch in book["submitted"]:
                while n < len(saved) and saved[n][0] <= signal:
                    _, sid, quantity = saved[n]
                    positions[sid] = positions.get(sid, 0) + quantity
                    need(positions[sid] >= 0, f"{year}, {name}, {sid}: отрицательный исходный архив")
                    n += 1
                snapshot = {k: whole(v, k) for k, v in book["signals"][signal]["positions"].items()}
                need({k: v for k, v in positions.items() if v} == snapshot,
                     f"{year}, {name}, {signal}: состояние архива")
                day = signals[signal][2]
                need(origin <= signal < day <= end, "Сессия исходной книги вне разрешенного года")
                seen = set()
                for ordinal, (sid, quantity, _) in enumerate(batch, 1):
                    need(sid not in seen, f"{year}, {name}, {signal}: повтор выпуска")
                    seen.add(sid)
                    original = whole(quantity, sid)
                    fill = fills.get((day, sid))
                    signed = 0 if fill is None else whole(fill[2], sid)
                    need(original and (not signed or 0 < abs(signed) <= abs(original) and signed * original > 0),
                         f"{year}, {name}, {sid}: знак или размер архивного исполнения")
                    status = "no_archived_fill" if fill is None else "full" if signed == original else "partial"
                    need(fill is None or signed, "Нулевая строка помечена исполнением")
                    if fill is not None:
                        observed_fills.add((day, sid))
                    key = (name, signal, sid)
                    if year == 2019:
                        volume = volumes19[signal, sid]
                        used_2019.add((signal, sid))
                    else:
                        x = a21[key]
                        need((int(x["signed_order"]), int(x["archive_fill_signed"] or 0), x["archive_fill_status"])
                             == (original, signed, status), f"{key}: архив против A21")
                        volume = {k: x[k] for k in ("lag", "execution", "lag_volume", "execution_volume",
                                                   "lag_status", "execution_status",
                                                   "lag_report_sha256", "execution_report_sha256")}
                        volume["symbol"] = x["lag_symbol"]
                        used_2020.add(key)
                    need(day == volume["execution"], f"{key}: выпуск и сессия")
                    settlement, delivery = delivery_timing(day, clearing, sessions) if signed > 0 else (None, None)
                    rows.append({
                        "year": year, "book": name, "security_id": sid, "signal": signal, "row_in_batch": ordinal,
                        "signed_order": original, "archived_fill": signed, "archive_fill_status": status,
                        "archive_units_at_signal": snapshot.get(sid, 0),
                        **volume, "settlement": settlement, "delivery": delivery,
                    })
                    count += 1
            need(observed_fills == fills.keys() and count == book["summary"]["submitted_lines"],
                 f"{year} {name}: полнота архивных подач")
    need(used_2019 == volumes19.keys() and used_2020 == a21.keys(), "Полнота соединения")
    need(sum(r["year"] == 2019 for r in rows) == 584 and len(rows) == 1181, "584 + 597 подач")
    return rows
