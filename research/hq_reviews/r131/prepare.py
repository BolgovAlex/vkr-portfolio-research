"""Подготовить одни и те же матрицы на сигнале. Последующий исход не открывается"""

import csv
import gzip
import json
import math
import sys
from pathlib import Path
from hashlib import sha256

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r130 import feed as old
from r130.results.sol_1 import api as joint
from r130.results.astra import api as model


def label(pair, row):
    field = "early_s03" if pair["day"] < "1995-02-01" else "snapshot"
    y = row[field]
    if y is None or not math.isfinite(y) or y < -1:
        raise ValueError((pair["day"], field, "Некорректное историческое изменение"))
    return y


def inputs(signal, history, known, indices, prev):
    day = signal["day"]
    model.calendar(signal, history)
    dates, order, masks, _ = joint.prepare(signal, history, indices)
    choice = joint.select_panel(dates, order, masks["EARLY"], 36)
    keys = choice["selected"]
    common = choice["common"]
    for p in history:
        if p["day"] not in known:
            usable = model.screen(p["rows"], "features")[0]
            known[p["day"]] = model.observed(p, usable, "EARLY")
    good = sum(known[d] >= 60 for d in dates)
    ready = len(keys) >= 8 and good >= 36
    info = dict(day=day, size=len(keys), common=len(common), good=good, ready=ready)
    keys = keys if ready else ()
    today = joint._Identity(signal["members"], day)
    oldkeys, prior = prev
    links = {}
    for k in keys:
        match = joint._link(k, today, prior)[0] if prior else None
        if match in oldkeys:
            links[k] = match
    values = [
        [signal["members"][k]["values"][field] for field in old.BFIELDS] for k in keys
    ]
    matrix = []
    if ready:
        for p in history:
            if p["day"] in common:
                identity = indices[p["day"]][1]
                row = []
                for k in keys:
                    target, reason = joint._link(k, today, identity)
                    if reason != "LINKED" or target is None:
                        raise ValueError((day, "Недоказанная связь"))
                    row.append(label(p, p["rows"][target]))
                matrix.append(row)
        if len(matrix) != len(common) or not set(keys) <= set(
            model.screen(signal["members"], "values")[0]
        ):
            raise ValueError((day, "Вход матрицы"))
    return dict(
        info,
        keys=keys,
        links=links,
        features=values,
        dates=common if ready else (),
        history=matrix,
    ), (keys, today)


def prepare(root, dest):
    with (HERE.parent / "r130/acceptance/output/access.csv").open() as f:
        control = {
            r["signal"]: r
            for r in csv.DictReader(f)
            if (r["mode"], r["sample"], r["minimum"]) == ("J16", "EARLY", "36")
        }
    known, indices, prev = {}, {}, ((), None)
    dataset = []
    for (signal, history), d in zip(old.windows(root), old.DAYS, strict=True):
        job, prev = inputs(signal, history, known, indices, prev)
        r = control[d]
        if (
            job["day"] != d
            or job["ready"] != (r["both"] == "True")
            or any(
                job[k] != int(r[f])
                for k, f in (("size", "count"), ("common", "common"), ("good", "good"))
            )
        ):
            raise ValueError((d, "Несовпадение R130"))
        dataset.append(job)
    if len(known) != 359 or sum(j["ready"] for j in dataset) != 235:
        raise ValueError("Разрыв входа")
    payload = "".join(
        json.dumps(j, separators=(",", ":"), allow_nan=False) + "\n" for j in dataset
    ).encode()
    file = dest / "jobs.gz"
    file.write_bytes(gzip.compress(payload, mtime=0))
    print(
        "Дат",
        len(dataset),
        "решений",
        sum(j["ready"] for j in dataset),
        "ширина",
        sum(len(j["keys"]) for j in dataset),
        "дней в матрицах",
        sum(len(j["dates"]) for j in dataset),
    )
    print(sha256(file.read_bytes()).hexdigest(), " jobs.gz")


if __name__ == "__main__":
    prepare(*map(Path, sys.argv[1:]))
