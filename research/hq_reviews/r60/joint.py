"""Совместная проверка подготовки R59. Бюджет на поиск и траектории равен нулю"""
import csv
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge as b
import synthetic
from bridge import c, kit, u

PATHS = ("nominal", "zero")


def save(folder, name, rows):
    with (folder / (name+".csv")).open("w", newline="", encoding="utf-8") as file:
        dst = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        dst.writeheader()
        dst.writerows(rows)


def key(obj):
    data = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def canonical(rows, fields=()):
    result = []
    for row in rows:
        rec = dict(row)
        for field in fields:
            if field == "source_close_usd" and row["admissible"] != "OK":
                continue
            value = row[field]
            if value not in ("", "UNKNOWN"):
                price = Decimal(value)
                c.require(price.is_finite() and price > 0 and price*100 == int(price*100), field, value)
                rec[field] = int(price*100)
        result.append(rec)
    return sorted(result, key=lambda x: x.get("security_id", ""))


def identical(left, right, day, group, fields=()):
    a, d = (canonical(rows, fields) for rows in (left, right))
    c.require(a == d, day, group, "CHANGED_SOURCE")
    return key(a)


def slices(data):
    summary = []
    total = [0]*5
    for signal, (days, ids) in data.grid.items():
        raw = data.src.marks[signal]
        marks = identical(data.marks(signal), raw, signal, "marks", ("mark_usd",))
        c.require(sorted(r["security_id"] for r in raw) == ids, signal, "MARK_SCOPE")
        for day in days:
            k = signal, day
            actions, prices = data.slices(signal, day)
            c.require(set(actions) == {"universe", "coverage", "events"}
                      and set(prices) == {"closes", "execution", "settlement"}, day, "SLICE_FIELDS")
            event_rows = data.events.get(k, [])
            quotes = data.closes[k]
            orders = data.execution.get(k, [])
            gap = sum(r["admissible"] != "OK" for r in quotes)
            blocked = sum(r["usability"] == "STOP" for r in event_rows)
            cover = data.coverage[k]
            c.require(sorted(r["security_id"] for r in cover) == ids
                      and sorted(r["security_id"] for r in quotes) == ids
                      and sorted(r["security_id"] for r in orders) == (ids if day == days[0] else []),
                      day, "SCOPE")
            context = {}
            for name, rows in (("coverage", cover), ("events", event_rows),
                               ("universe", data.src.universe[signal])):
                context[name] = identical(actions[name], rows, day, name)
            for name, rows in (("closes", quotes), ("execution", orders), ("settlement", data.settle[day])):
                fields = () if name == "settlement" else ("admissible_close_usd","source_close_usd")
                context[name] = identical(prices[name], rows, day, name, fields)
            counts = [len(quotes), len(orders), len(event_rows), gap, blocked]
            total = [a+d for a,d in zip(total, counts)]
            summary.append(dict(signal=signal, session=day, keys=len(ids), execution=len(orders),
                                events=len(event_rows), gap=gap, unsupported=blocked, marks=marks,
                                session_sha256=key(context)))
    c.require(len(summary) == 252 and total == [10319,490,152,43,14], "YEAR", total)
    return summary


def stage_cases(data, work):
    table = []
    for model in c.MODELS:
        adapter = b.load("sol_1" if model == "M" else "astra")
        for account in (kit.start(model), u.march_start(model), u.march_end(model)):
            day = account["date"]
            name = model+"_"+day
            req = data.inputs(account)
            ref = json.loads((b.PREV/"kit"/(name+".json")).read_text())
            c.require(req == ref, name, "KIT_INPUT")
            dest = work/name
            plan = b.checked(adapter.process, deepcopy(req), dest)
            argv, files = plan["argv"], plan["files"]
            c.require(isinstance(argv, list) and argv and all(isinstance(s, str) and s and
                      not Path(s).is_absolute() for s in argv), name, "ARGV")
            c.require(isinstance(files, dict) and files, name, "EMPTY")
            for path, digest in files.items():
                target = dest/path
                c.require(not Path(path).is_absolute() and ".." not in Path(path).parts
                          and target.resolve().is_relative_to(dest.resolve()) and not target.is_symlink()
                          and target.is_file() and c.digest(target) == digest, name, path, "STAGE")
            refusal = adapter.process(dict(req, op="verify"), dest)
            c.require(refusal["status"] in ("STOP", "UNKNOWN") and refusal["issues"],
                      name, "MISSING_EVIDENCE")
            table.append(dict(model=model, signal=day, holdings=len(req["holdings"]), request=key(req),
                              files=len(files), manifest=key(files), argv=key(argv),
                              absent_result=refusal["status"], searches=0, authorization="NOT_GRANTED"))
    return table


def join(out):
    c.pins()
    c.require(kit.schedule() == json.loads((b.PREV/"kit/schedule.json").read_text()), "SLOTS")
    evidence = []
    for path in PATHS:
        data = b.Data(path)
        with tempfile.TemporaryDirectory() as work:
            evidence.append((slices(data), stage_cases(data, Path(work))))
    for group, left, right in zip(("SLICES","STAGES"), *evidence):
        for i, pair in enumerate(zip(left,right)):
            c.require(pair[0] == pair[1], group, i, "ZERO_DIFFERENCE")
        c.require(len(left) == len(right), group, "LENGTH")
    out.mkdir()
    save(out, "slices", evidence[0][0])
    save(out, "stages", evidence[0][1])
    save(out, "synthetic", synthetic.test(b.load("sol_2")))
    print("MATCH 2 preparations, 252 daily inputs, 9 stages, 4 synthetic checks, 0 searches")


if __name__ == "__main__":
    join(Path(sys.argv[1]))
