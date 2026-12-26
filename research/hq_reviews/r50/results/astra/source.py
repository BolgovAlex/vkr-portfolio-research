"""Подготовленная панель штаба и точный стык R25-R33"""

import csv
import hashlib
import io
import json
from fractions import Fraction as F
from pathlib import Path

PIN = "6094f6851256bac267abe00646950bb5c1efc2e33728857a34a50e3619136240"
MODELS = ("B", "H", "M")
PAIRS = ("B-H", "H-M", "B-M")
SCOPE = "PREFIX_R25_R33"
COLUMNS = ("cash_micro", "pending_micro", "rights_micro", "equity_micro", "nav_micro")
EARLY = ("archive_settled_usd", "archive_unsettled_usd", "archive_rights_usd",
         "archive_equity_usd", "archive_nav_usd")
LATE = ("cash_model_usd", "pending_sales_usd", "open_rights_usd", "equity_usd", "nav_usd")


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP: {label}")


def read(root):
    data = Path(__file__).with_name("inputs.json").read_bytes()
    require(hashlib.sha256(data).hexdigest() == PIN, "inputs.json")
    tables = {}
    for path, digest in json.loads(data)["inputs"].items():
        raw = (root / path).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == digest, path)
        name = Path(path).stem
        if name == "daily":
            name = Path(path).parent.name if "/r25/" in path else "R33"
        tables[name] = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    return tables


def prepare(tables):
    levels = {}
    dates = {}
    for row in tables["panel"]:
        m, t = row["model"], int(row["step"])
        key = m, t
        require(m in MODELS and 0 <= t <= 40 and key not in levels, key)
        require(row["scope"] == SCOPE and row["source"] == ("R25" if t <= 22 else "R33"), key)
        require(dates.setdefault(t, row["date"]) == row["date"], key)
        levels[key] = tuple(int(row[c]) for c in COLUMNS)
        require(sum(levels[key][:-1]) == levels[key][-1] > 0, key)
    require(len(levels) == 123, "panel")
    days = [dates[j] for j in range(41)]
    require(days == sorted(set(days)), "dates")
    require([days[i] for i in (0, 1, 21, 22, 40)] ==
            ["2019-12-31", "2020-01-02", "2020-01-31", "2020-02-03", "2020-02-28"], "cutoffs")
    for m in MODELS:
        require(levels[m, 0] == (100000000000, 0, 0, 0, 100000000000), m)
        early = {r["date"]: r for r in tables[m] if r["book"] == m}
        late = {r["date"]: r for r in tables["R33"] if r["path"] == "nominal" and r["model"] == m}
        require(len(early) == len(tables[m]) == 23 and len(late) == 19, m)
        for start, end, rows, columns in ((0, 22, early, EARLY), (22, 40, late, LATE)):
            for t in range(start, end+1):
                day = days[t]
                require(day in rows, (m, day))
                components = tuple(F(rows[day][c]) * 1000000 for c in columns)
                require(components == levels[m, t], (m, day, "components"))
    require(len(tables["R33"]) == 57, "R33")
    fills = tables["trades"]
    require(len(fills) == 64 and all(r["scope"] == SCOPE and int(r["signed_qty"]) for r in fills),
            "fills")
    executions = {days.index(r["execution"]) for r in fills}
    require(executions == {1, 22} and
            {(r["model"], r["signal"], r["execution"]) for r in fills} ==
            {(m, days[t-1], days[t]) for m in MODELS for t in executions}, "execution days")
    return days, {m: [levels[m, t][-1] for t in range(41)] for m in MODELS}, sorted(executions)


def relative(nav, pair):
    a, b = (nav[m] for m in pair.split("-"))
    return [F(x*b[0], y*a[0]) for x, y in zip(a, b, strict=True)]
