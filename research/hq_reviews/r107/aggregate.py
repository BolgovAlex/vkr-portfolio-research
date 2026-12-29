"""Выпустить только помесячные численности по PERMNO, без признаков"""

import csv
import json
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
S = spec_from_file_location("panel_source", HERE / "source.py")
src = module_from_spec(S)
S.loader.exec_module(src)
need = src.require
DEPTH = (1, 12, 61, 62)


def sequence():
    return [(1966 + (10 + i) // 12) * 100 + (10 + i) % 12 + 1 for i in range(661)]


def counts(values, start=61):
    """Только прошлое и текущая строка. Нет месяца - нет зависимой ширины"""
    past = set()
    run = {}
    closed = 0
    known = True
    rows = []
    for i, ids in enumerate(values):
        if ids is None:
            run = {}
            known = False
            closed = 0
        else:
            run = {int(k): run.get(int(k), 0) + 1 for k in ids}
            closed += 1
        if i >= start:
            now = set(run)
            item = {
                f"n{n}": sum(v >= n for v in run.values()) if closed >= n else None
                for n in DEPTH
            }
            item["new_seen"] = len(now - past) if known else None
            item["back"] = (
                sum(length == 1 and k in past for k, length in run.items())
                if known
                else None
            )
            rows.append(item)
        past.update(run)
    return rows


def compare_tail(values, start=61):
    """Второй способ подсчета, после фиксации исходных ширин"""
    import numpy as np

    # Наблюдавшиеся ключи используются здесь только как индексы двоичной матрицы
    ids = np.unique(np.concatenate([v for v in values if v is not None]))
    mask = np.zeros((len(values), len(ids)), dtype=bool)
    known = np.array([v is not None for v in values])
    for i, v in enumerate(values):
        if v is not None:
            mask[i, np.searchsorted(ids, v)] = True
            need(int(mask[i].sum()) == len(v), "uniqueness")
    current = []
    changes = []
    terminal = []
    for i in range(start, len(values)):
        cur = {}
        held = {}
        leaving = {}
        for n in DEPTH:
            ok = known[i + 1 - n : i + 1].all()
            active = mask[i + 1 - n : i + 1].all(axis=0)
            cur[f"n{n}"] = int(active.sum()) if ok else None
            held[f"last{n}"] = (
                int((active & mask[-1]).sum()) if ok and known[-1] else None
            )
            if i + 1 < len(values):
                leaving[f"lost{n}"] = (
                    int((active & ~mask[i + 1]).sum()) if ok and known[i + 1] else None
                )
        current.append(cur)
        terminal.append(held)
        if i + 1 < len(values):
            pair = known[i] and known[i + 1]
            leaving["retained"] = int((mask[i] & mask[i + 1]).sum()) if pair else None
            leaving["arrivals"] = int((~mask[i] & mask[i + 1]).sum()) if pair else None
            changes.append(leaving)
    windows = []
    for years in (25, 35, 40, 50):
        size = 12 * years
        if len(current) < size:
            continue
        ok = known[-size:].all()
        block = mask[-size:]
        windows.append(
            {
                "years": years,
                "unique_ids": int(block.any(axis=0).sum()) if ok else None,
                "always": int(block.all(axis=0).sum()) if ok else None,
                "first": int(block[0].sum()) if known[-size] else None,
                "last": int(block[-1].sum()) if known[-1] else None,
                "both_ends": int((block[0] & block[-1]).sum())
                if known[-size] and known[-1]
                else None,
            }
        )
    return current, changes, terminal, windows


def write(path, rows):
    with path.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def build(groups, dest):
    axis = sequence()
    need(set(groups) <= set(axis), "period")
    values = [groups.get(ym) for ym in axis]
    rows = counts(values)
    need(len(rows) == 600, "calendar")
    for n in (1, 39, 300, 599):
        need(counts(values[: 61 + n]) == rows[:n], "prefix")
    baseline, changes, last, windows = compare_tail(values)
    for i, (r, b) in enumerate(zip(rows, baseline, strict=True)):
        need(all(r[k] == v for k, v in b.items()), "history")
        if i and r["new_seen"] is not None:
            need(r["new_seen"] + r["back"] == changes[i - 1]["arrivals"], "arrivals")

    def key(data):
        return [
            {"ym": ym, **r}
            for ym, r in zip(axis[61 : 61 + len(data)], data, strict=True)
        ]

    dest.mkdir()
    for name, data in [
        ("current", rows),
        ("changes", changes),
        ("terminal", last),
        ("windows", windows),
    ]:
        write(dest / (name + ".csv"), data if name == "windows" else key(data))


def main(cache, dest, online):
    monthly, parts = src.run(cache, online)
    need(json.loads((HERE / "ranges.json").read_text()) == parts, "range digest")
    build(monthly, dest)


if __name__ == "__main__":
    try:
        need(len(sys.argv) == 4 and sys.argv[3] in ("online", "offline"), "usage")
        main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] == "online")
    except ValueError as e:
        sys.exit(str(e) if str(e).startswith("STOP ") else "STOP input")
    except Exception as e:  # noqa: BLE001
        sys.exit("STOP " + type(e).__name__)
