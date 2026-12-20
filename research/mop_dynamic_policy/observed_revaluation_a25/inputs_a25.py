"""Проверка закрепленных книг и связывание строк A25."""
import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parent
HQ = "a7544aed6d6a698286250bd105d0628d1f9bab8d"
BASE = "f434111fe22c259a61ba0f2f3e01042a452af96c"
BOOK_NAMES = {"historical_standard": "H", "boosted_standard": "B", "markowitz_standard": "M"}
MODELS = ("H", "B", "M")
PRIORITY = (("H", "2020-02-28"), ("B", "2020-02-28"), ("M", "2020-02-28"), ("B", "2020-11-30"))
ORIGIN = "2019-12-31"
LAST_SIGNAL = "2020-11-30"
LAST_EXECUTION = "2020-12-01"
D = Decimal
FEE = D("0.0003")
CASH_FIELDS = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd")


@dataclass(frozen=True)
class Trade:
    sid: str
    mark: Decimal
    held: int
    submitted: int
    limit: Decimal | None
    qty: int
    price: Decimal | None
    fee: Decimal
    status: str


@dataclass(frozen=True)
class Packet:
    model: str
    signal: str
    execution: str
    signal_at: str
    close_at: str
    close_available_at: str
    nav: Decimal
    settled: Decimal
    unsettled: Decimal
    receivables: Decimal
    trades: tuple[Trade, ...]
    archived_end: dict | None


def need(ok, reason):
    if not ok:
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


def whole(value):
    exact = D(value)
    need(exact.is_finite() and exact == exact.to_integral_value(), f"Нецелое количество {value}")
    return int(exact)


def money(value):
    amount = D(value)
    need(amount.is_finite(), f"Не определена сумма {value}")
    return amount


def timestamp(text):
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    need(value.utcoffset() is not None, "Метка без часового пояса")
    return value


def read_inputs(repo):
    pins = json.loads((ROOT / "inputs.json").read_bytes())
    flat = {}
    raw = {}
    for group in pins.values():
        for key, pin in group["files"].items():
            address = f"{group['rev']}:{pin['path']}"
            need(git(repo, "rev-parse", address).strip().decode() == pin["git_blob"], f"{key}: Git blob")
            value = git(repo, "show", address)
            need(digest(value) == pin["sha256"], f"{key}: SHA-256")
            flat[key] = pin
            raw[key] = value
    need(pins["hq"]["rev"] == HQ and pins["base"]["rev"] == BASE, "Ревизии задания и исходной книги")
    for key in ("packets", "observed", "limits", "observed_code", "hq_manifest", "a22_rows"):
        actual = git(repo, "rev-parse", f"{HQ}:{flat[key]['path']}").strip().decode()
        need(actual == flat[key]["git_blob"], f"{key}: расхождение с выпуском R17")
    hq = json.loads(raw["hq_manifest"])
    for key in ("a22_rows", "trade_dates"):
        need(hq[flat[key]["path"]] == flat[key]["sha256"], f"{key}: вход, закрепленный штабом")
    archive = json.loads(raw["book"])
    input_receipts = {x["path"]: x["sha256"] for x in archive["inputs"]}
    for key in ("sessions", "trade_dates", "signal_marks", "daily_marks", "events", "corrections", "gaps",
                "continuation_marks", "continuation_events", "cash_r2", "cash_r3", "xel_marks", "split_terms",
                "ledger_settings", "ledger_code", "ledger_continuity_code", "ledger_r3_code"):
        receipt = flat[key]
        need(input_receipts[receipt["path"]] == receipt["sha256"], f"{key}: квитанция исходной книги")
    need(money(json.loads(raw["ledger_settings"])["commission_bps_per_side"]) / 10000 == FEE, "Ставка комиссии")
    return raw, {key: group["rev"] for key, group in pins.items()}


def calendar(raw):
    sessions = unique((r for r in csv_rows(raw["sessions"]) if ORIGIN <= r["session_date"] <= LAST_EXECUTION),
                      lambda r: r["session_date"], "Сессии")
    dates = sorted(sessions)
    executions = {day: dates[i + 1] for i, day in enumerate(dates[:-1])
                  if sessions[day]["monthly_signal_at_utc"] and day <= LAST_SIGNAL}
    need(len(executions) == 12 and executions[LAST_SIGNAL] == LAST_EXECUTION, "12 дат сигнала")
    clearing = unique((r for r in csv_rows(raw["trade_dates"]) if ORIGIN <= r["trade_date"] <= LAST_EXECUTION),
                       lambda r: r["trade_date"], "Расчеты")
    return sessions, executions, clearing


def mark_limit(held, qty, price, limit, fee):
    need(qty and held + qty >= 0 and price > 0 and limit > 0, "Количество или цена исполнения")
    need((qty > 0 and price <= limit) or (qty < 0 and price >= limit), "Исполнение вне лимита")
    need(fee == abs(qty) * price * FEE, "Комиссия фактической сделки")


def join_trade(row, submission, fill, a22):
    sid = row["security_id"]
    held, qty, mark = whole(row["held"]), whole(row["sent"]), money(row["mark"])
    need(mark > 0 and held >= 0, f"{sid}: исходный лот и отметка")
    if qty == 0:
        need(submission is None and fill is None and a22 is None, f"{sid}: лишняя архивная строка")
        return Trade(sid, mark, held, 0, None, 0, None, D(0), "no_submission")
    need(submission is not None and a22 is not None, f"{sid}: пропуск подачи")
    limit = money(row["limit"])
    need((whole(submission[1]), money(submission[2]), whole(a22["signed_order"]),
          whole(a22["archive_units_at_signal"])) == (qty, limit, qty, held),
         f"{sid}: подача или состояние против A22")
    if fill is None:
        need(a22["archived_fill"] == "0" and a22["archive_fill_status"] == "no_archived_fill",
             f"{sid}: статус отказа")
        return Trade(sid, mark, held, qty, limit, 0, None, D(0), "no_archived_fill")
    actual, price, fee = whole(fill[2]), money(fill[3]), money(fill[4])
    need(actual == qty == whole(a22["archived_fill"]) and a22["archive_fill_status"] == "full",
         f"{sid}: несовпадение архивного объема")
    mark_limit(held, actual, price, limit, fee)
    return Trade(sid, mark, held, qty, limit, actual, price, fee, "full")


def archived_packets(raw, sessions, executions):
    original = as_json(raw["book"])["branches"]
    books = {model: original[name] for name, model in BOOK_NAMES.items()}
    packet_groups = {}
    for x in csv_rows(raw["packets"]):
        if x["rule"] == "archive":
            packet_groups.setdefault((x["model"], x["signal"]), []).append(x)
    a22 = unique((r for r in csv_rows(raw["a22_rows"])
                  if (r["year"], r["timing"], r["bp"]) == ("2020", "lag", "1") and r["book"] in BOOK_NAMES),
                 lambda r: (BOOK_NAMES[r["book"]], r["signal"], r["security_id"]), "Исходная копия A22")
    observed = unique(csv_rows(raw["observed"]), lambda r: (r["model"], r["signal"]), "Контроль HQ")
    need(len(packet_groups) == len(observed) == 36 and packet_groups.keys() == observed.keys()
         and len(a22) == 465, "Область archive H, B и M")
    result = []
    used_fills = set()
    for model in MODELS:
        book = books[model]
        book_fills = unique(book["fills"], lambda r: (r[0], r[1]), f"{model} исходные исполнения")
        batches = unique(book["submitted"], lambda r: r[0], f"{model} исходные подачи")
        end_days = set(executions) | set(executions.values())
        daily = unique((x for x in book["daily"] if x["date"] in end_days), lambda r: r["date"],
                       f"{model} целевые дневные отметки")
        need(batches.keys() == executions.keys() and set(book["signals"]) == set(executions),
             f"{model}: окно сигналов")
        for signal, execution in executions.items():
            snapshot = book["signals"][signal]
            start = daily[signal]
            settled, unsettled, receivables = (money(snapshot[k]) for k in CASH_FIELDS)
            need(all(money(snapshot[k]) == money(start[k]) for k in (*CASH_FIELDS, "nav_usd")),
                 f"{model} {signal}: денежное состояние на сигнале")
            lines = unique(packet_groups[model, signal], lambda r: r["security_id"], f"{model} {signal}")
            submitted = unique(batches[signal][2], lambda r: r[0], f"{model} {signal} подачи")
            need(submitted.keys() == {sid for sid, row in lines.items() if whole(row["sent"])},
                 f"{model} {signal}: ключи подач")
            trades = []
            for sid, row in lines.items():
                key = model, signal, sid
                archive = a22.pop(key, None)
                if archive is not None:
                    need(archive["execution"] == execution, f"{key}: сессия A22")
                fill = book_fills.get((execution, sid))
                trades.append(join_trade(row, submitted.get(sid), fill, archive))
                if fill is not None:
                    used_fills.add((model, execution, sid))
            held = {x.sid: x.held for x in trades if x.held}
            need(held == {sid: whole(n) for sid, n in snapshot["positions"].items()},
                 f"{model} {signal}: все исходные позиции")
            nav = money(snapshot["nav_usd"])
            equity = sum((x.held * x.mark for x in trades), D(0))
            need(equity == money(start["marked_positions_usd"]) and len(held) == start["position_count"]
                 and equity + settled + unsettled + receivables == nav, f"{model} {signal}: исходный NAV")
            signal_at = timestamp(sessions[signal]["monthly_signal_at_utc"])
            close_at = timestamp(sessions[execution]["close_at_utc"])
            close_available = timestamp(sessions[execution]["daily_bar_available_at_utc"])
            need(signal_at < close_at <= close_available, "Порядок сигнала и закрывающей оценки")
            result.append(Packet(model, signal, execution, signal_at.isoformat(), close_at.isoformat(),
                                 close_available.isoformat(), nav, settled, unsettled, receivables,
                                 tuple(sorted(trades, key=lambda x: x.sid)), daily.get(execution)))
        needed = {(model, day, sid) for day, sid in book_fills}
        need(needed <= used_fills, f"{model}: лишнее исходное исполнение")
    need(not a22 and len(used_fills) == 442 and sum(t.submitted != 0 for x in result for t in x.trades) == 465,
         "465 подач и 442 исполнения")
    priority = {key: i for i, key in enumerate(PRIORITY)}
    result.sort(key=lambda x: (priority.get((x.model, x.signal), len(PRIORITY)), x.signal, MODELS.index(x.model)))
    return result, books, observed


def market_scope(packets, books, sessions):
    signal_keys, daily_keys, held_by_day = {}, {}, {}
    for x in packets:
        signal_keys.setdefault(x.signal, set()).update(t.sid for t in x.trades if not t.held)
        daily_keys.setdefault(x.signal, set()).update(t.sid for t in x.trades if t.held)
        daily_keys.setdefault(x.execution, set()).update(t.sid for t in x.trades if t.held + t.qty > 0)
    for book in books.values():
        by_session = {}
        for date, sid, qty, _, _ in book["fills"]:
            need(ORIGIN < date <= LAST_EXECUTION, "Область исполнений")
            by_session.setdefault(date, []).append((sid, whole(qty)))
        held = {}
        for date in sorted(sessions):
            if date == ORIGIN:
                continue
            active = held_by_day.setdefault(date, set())
            active.update(sid for sid, qty in held.items() if qty)
            for sid, qty in by_session.get(date, []):
                held[sid] = held.get(sid, 0) + qty
                need(held[sid] >= 0, f"{date}, {sid}: отрицательный исходный архив")
    return signal_keys, daily_keys, held_by_day


def match_observed(packet, metrics, expected):
    need(expected["submitted"] == str(sum(t.submitted != 0 for t in packet.trades))
         and expected["unfilled"] == str(sum(t.status == "no_archived_fill" for t in packet.trades)),
         "Покрытие контрольной строки штаба")
    for key, value in metrics.items():
        need(Fraction(expected[key]) == Fraction(value), f"{packet.model} {packet.signal}: контроль HQ {key}")
