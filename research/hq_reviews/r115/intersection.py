"""Однократная сверка штаба. Повтор по частной проекции закрыт"""

import json
import os
import re
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
spec = spec_from_file_location("public115", HERE / "prepare.py")
public = module_from_spec(spec)
spec.loader.exec_module(public)
check = public.check
CODES = ("absent", "positive", "quote", "zero", "blank")
GROUPS = ("all", "p60")


def identify(row, funds):
    if row["archive_ticker"] == "CBE-201211":
        if not funds or any(
            f["archive_ticker"] != row["archive_ticker"]
            or f["as_of_date"] != row["effective_date"]
            for f in funds
        ):
            return None
        values = {f["permno"] for f in funds}
        ids = list(values)
    else:
        text = row["mark_source"]
        if text.count("PERMNO") != 1:
            return None
        ids = re.findall(r"\bPERMNO\s+(\d+)\b", text)
    if len(ids) != 1 or not re.fullmatch(r"[1-9][0-9]*", ids[0]):
        return None
    return int(ids[0])


def targets(events, funds):
    groups = defaultdict(set)
    unresolved = 0
    for row in events:
        k = identify(row, funds)
        if k is None:
            unresolved += 1
            continue
        for field in ("gap_start", "effective_date"):
            groups[row[field][:7]].add(k)
    return groups, unresolved


def classify(arrays, refs, wanted):
    key, full, run, price = (arrays[k] for k in ("key", "full", "p_run", "end_price"))
    check(all(a.ndim == 1 and len(a) == len(key) for a in (key, full, run, price)))
    check(
        all(a.dtype.kind in "iu" for a in (key, run, price)) and full.dtype.kind == "b"
    )
    check((key > 0).all() and (run >= 0).all() and len(set(key)) == len(key))
    check((price >= 0).all() and (price < len(CODES)).all())
    index = {int(k): i for i, k in enumerate(key) if k in wanted}
    result = {}
    for group, mask in zip(GROUPS, (full, full & (run >= 60)), strict=True):
        expected = refs[group]
        check(int(expected["n"]) == int(mask.sum()))
        for i, name in enumerate(CODES):
            check(int(expected[name]) == int((mask & (price == i)).sum()))
        result[group] = Counter(
            "missing_key"
            if k not in index
            else "not_selected"
            if not mask[index[k]]
            else CODES[price[index[k]]]
            for k in wanted
        )
    return result


def checked_bytes(blob, digest):
    check(sha256(blob).hexdigest() == digest)
    return BytesIO(blob)


def once(source, dest):
    dest.mkdir(mode=0o700, exist_ok=False)
    (dest / "started").touch(exist_ok=False)
    events = public.load(public.EVENTS, "gap_start", "effective_date")
    funds = public.load(public.CBE, "as_of_date", "prior_as_of_date")
    months, unknown = targets(events, funds)
    check(len(events) == 13 and years_ok(months))
    reference = defaultdict(dict)
    for row in public.load(HERE.parent / "r114/shared/outcomes.csv"):
        m, g = row["month"], row["group"]
        if m in months and g in GROUPS:
            check(g not in reference[m] and row["end"][:7] == m)
            reference[m][g] = row
    digests = {}
    for line in (source / "monthly.sha256").read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        file = Path(name.strip()).name
        if file.endswith(".npz") and file[:-4] in months:
            check(file not in digests)
            digests[file] = digest
    totals = {g: Counter() for g in GROUPS}
    for month, wanted in sorted(months.items()):
        name = month + ".npz"
        check(name in digests and set(reference[month]) == set(GROUPS))
        buf = checked_bytes((source / "monthly" / name).read_bytes(), digests[name])
        with np.load(buf, allow_pickle=False) as arrays:
            result = classify(arrays, reference[month], wanted)
        for g in GROUPS:
            totals[g].update(result[g])
    (dest / "aggregate.json").write_text(
        json.dumps({"unmapped": unknown, "groups": totals}, sort_keys=True) + "\n"
    )


def years_ok(months):
    return bool(months) and all("1997-01" <= m <= "2021-12" for m in months)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        # Использовать только в первом допущенном проходе
        once(Path(sys.argv[1]), Path(sys.argv[2]))
    except Exception:  # noqa: BLE001 - не выводить части частных строк
        sys.exit("STOP")
    print("PASS")
