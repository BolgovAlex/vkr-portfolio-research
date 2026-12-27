"""Сверка горизонта закрытие-к-закрытию по сохраненному календарю США"""
import csv
import hashlib
from collections import Counter
from decimal import Decimal
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HQ.parents[1]
SOURCE = HQ / "r25"
EMPTY = "UNKNOWN"


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write(folder, name, rows):
    with (folder / name).open("x", encoding="utf-8", newline="") as stream:
        table = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        table.writeheader()
        table.writerows(rows)


def unique(rows, *keys):
    data = {}
    for row in rows:
        key = tuple(row[k] for k in keys)
        if key in data:
            raise ValueError(key)
        data[key] = row
    return data


def locked(relative, inputs):
    path = SOURCE / relative
    if hashlib.sha256(path.read_bytes()).hexdigest() != inputs[path.relative_to(ROOT).as_posix()]:
        raise ValueError(relative)
    return read(path)


def prepare():
    locks = {r["path"]:r["sha256"] for r in read(HQ / "r58/inputs/manifest.csv")}
    windows = locked("inputs/windows.csv", locks)
    days = locked("inputs/sessions.csv", locks)
    calendar = {r["date"]:r["signal"] for r in days}
    if len(windows) != 12 or len(calendar) != len(days) or len(days) != 252 or list(calendar) != sorted(calendar):
        raise ValueError("sessions")
    for w in windows:
        dates = [d for d,s in calendar.items() if s == w["signal"]]
        if (dates[0], dates[-1], len(dates)) != (w["execution"], w["end"], int(w["sessions"])):
            raise ValueError(w["signal"])
    keys = ("date","security_id")
    closes = unique(locked("results/terra_a/closes.csv", locks), *keys)
    cov = unique(locked("results/terra_b/final/coverage.csv", locks), *keys)
    events = unique(locked("results/terra_b/final/events.csv", locks), *keys)
    if locked("results/terra_b/final/off_grid_events.csv", locks) or set(closes) != set(cov) or events.keys() - cov.keys():
        raise ValueError("coverage")
    for key, row in cov.items():
        marker = ("1","REPORTED") if key in events else ("0","NO_SOURCE_ROW")
        if (row["event_rows"], row["source_observation"]) != marker:
            raise ValueError(key)
        if any(table[key]["signal"] != calendar[key[0]] for table in (closes, cov, events) if key in table):
            raise ValueError(key)
    active = read(HQ / "r64/panel/signals.csv")
    forecast = unique(locked("results/astra/forecasts.csv",locks), "signal","security_id","method")
    expected = {(a["signal"],a["security_id"],m) for a in active for m in ("history","boosted_market")}
    if len(expected) != 384 or set(forecast) != expected or len(active) != 192:
        raise ValueError("forecast keys")
    for a in active:
        for m in ("history","boosted_market"):
            r = forecast[a["signal"],a["security_id"],m]
            if r["ordinal"] != a["ordinal"] or not r["last_train_exit"] < r["signal"] or r["status"] != "PASS":
                raise ValueError(a)
    return windows, calendar, closes, events, active


def price(row):
    if row and row["admissible"] == "OK" and row["unit"] == "USD" and Decimal(row["admissible_close_usd"]) > 0:
        return row["admissible_close_usd"]
    return EMPTY


def build(folder):
    windows, calendar, closes, events, active = prepare()
    panel, rights, gaps = [], [], []
    for i, w in enumerate(windows):
        signal, entry, end = w["signal"], w["execution"], w["end"]
        exit_date = windows[i+1]["execution"] if i+1 < len(windows) else None
        dates = [d for d in calendar if entry <= d <= (exit_date or end)]
        names = [a for a in active if a["signal"] == signal]
        if len(names) != 16 or [int(a["ordinal"]) for a in names] != list(range(1,17)):
            raise ValueError(signal)
        for a in names:
            sid = a["security_id"]
            pair = dict(signal=signal,security_id=sid)
            amount = Decimal(0)
            missing = []
            for date in dates:
                row = closes.get((date,sid))
                act = events.get((date,sid))
                if price(row) == EMPTY:
                    missing.append("PRICE")
                    gaps.append(dict(**pair,date=date,kind="PRICE",reason=row["reason"] if row else "NO_KEY"))
                if not act:
                    continue
                include = date > entry
                accepted = (act["event_type"] == "dividends" and act["usability"] == "CONDITIONAL" and
                            act["basis_failure"] == act["cash_failure"] == "False" and act["cash_per_share_usd"])
                if accepted and Decimal(act["cash_per_share_usd"]) < 0:
                    raise ValueError(act)
                if include and accepted:
                    amount += Decimal(act["cash_per_share_usd"])
                if not accepted and (include or act["event_type"] != "dividends"):
                    missing.append("CASH" if act["event_type"] == "dividends" else "BASIS")
                    gaps.append(dict(**pair,date=date,kind=missing[-1],reason=act["source_status"]))
                rights.append(dict(**pair,date=date,boundary="ENTRY" if not include else "EXIT" if date == exit_date else "INSIDE",
                                   event_type=act["event_type"],usability=act["usability"],
                                   rate_usd=act["cash_per_share_usd"] if accepted else EMPTY,
                                   scheduled=act["scheduled_date"] or EMPTY))
            status = "INCOMPLETE" if not exit_date else EMPTY if missing else "CONDITIONAL"
            panel.append(dict(**pair,ordinal=a["ordinal"],entry=entry,exit=exit_date or EMPTY,end=end,
                              signal_cents=a["mark_cents"],entry_usd=price(closes.get((entry,sid))),
                              exit_usd=price(closes.get((exit_date,sid))),end_usd=price(closes.get((end,sid))),
                              known_rights_usd=str(amount),sessions_seen=len(dates),
                              missing="|".join(sorted(set(missing))) or "NONE",status=status))
    if len(panel) != 192 or sum(r["status"] == "INCOMPLETE" for r in panel) != 16:
        raise ValueError("calendar horizon")
    folder.mkdir()
    for name,rows in (("panel.csv",panel),("events.csv",rights),("gaps.csv",gaps)):
        write(folder,name,rows)
    print("PAIR",dict(Counter(r["status"] for r in panel)),"EVENTS",len(rights),"GAPS",len(gaps))


if __name__ == "__main__":
    build(Path(sys.argv[1]))
