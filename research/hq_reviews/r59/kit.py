"""Входы сборки R59. Только подготовка и передача, без поиска и движения счета"""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import interfaces as u
from interfaces import c


def start(model):
    c.require(model in c.MODELS, "MODEL")
    return dict(model=model, date="2019-12-31", cash_micro=100000000000, unsettled=[],
                rights=[], stock={}, marks_cents={}, nav_micro=100000000000)


def stage(account, forecast, prepared):
    c.require(forecast["status"] == prepared["status"] == "OK", "UPSTREAM")
    day, model = account["date"], account["model"]
    c.require(day == forecast["forecast"]["signal"] == prepared["state"]["signal"]
              and model == prepared["state"]["model"], "DATE_OR_MODEL")
    return dict(op="stage", model=model, date=day, forecast=forecast["forecast"],
                matrix_sha256=forecast["matrix_sha256"], state=prepared["state"],
                holdings=prepared["holdings"], quotes=prepared["quotes"])


def schedule():
    grid = c.calendar()
    rows = c.read(c.HQ/"r29/inputs/slots.csv")
    slots = []
    for path in ("nominal", "zero"):
        for signal, (days, _) in grid.items():
            for model in c.MODELS:
                pos = len(slots)
                row = rows[pos]
                c.require((row["path"], row["model"], row["signal"]) == (path, model, signal)
                          and int(row["slot"]) == pos+1 and row["execution"] == days[0]
                          and row["end"] == days[-1] and int(row["sessions"]) == len(days)
                          and row["authorization"] == "NOT_GRANTED" and int(row["representations"]) == 4,
                          pos+1, "SLOT")
                slots.append(dict(slot=pos+1, path=path, model=model, signal=signal, days=days,
                                  authorization="NOT_GRANTED"))
    c.require(len(rows) == len(slots) == 72, "SLOT_COUNT")
    return slots


def write(folder, name, obj):
    data = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    (folder/name).write_bytes((data+"\n").encode())


def build(out):
    c.pins()
    src = u.Inputs()
    services = u.Services()
    out.mkdir()
    write(out, "schedule.json", schedule())
    for model in c.MODELS:
        for account in (start(model), u.march_start(model), u.march_end(model)):
            day = account["date"]
            forecast = services.call(src.forecast(model, day))
            prepared = services.call(src.portfolio(account))
            job = stage(account, forecast, prepared)
            write(out, f"{model}_{day}.json", job)
    print("READY 9 stage inputs, 72 slots NOT_GRANTED, searches 0")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
