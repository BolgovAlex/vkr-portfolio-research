"""Подготовить только прошлые пары snapshot и ранней проверки из разрешенных проекций"""

import sys
from hashlib import sha256
from itertools import pairwise
from math import isfinite
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r124.prepare import save, store
from r128 import feed as source
from r129.prepare import form
from r130 import feed


def past(origin, ledger):
    frames = source.frames(
        feed.MONTHS[-2], origin, first=feed.MONTHS[0], include=("funds", "history")
    )
    for (a, b), e in zip(pairwise(frames), feed.MONTHS[1:-1], strict=True):
        s = a["day"]
        if b["start"] != s or b["day"] != e:
            raise ValueError(e)
        members = form(a)["members"]
        rows = {}
        for h in b["history"]:
            k = h["ticker"]
            if k in rows or h["start"] != s or h["end"] != e:
                raise ValueError("Повтор или дата")
            m = members[k]
            x = h["estimates"]["snapshot"]
            v = x["value"]
            if v is not None and (type(v) not in (int, float) or not isfinite(v)):
                raise ValueError(e)
            alt = h["estimates"]["s03"]["value"] if e < "1995-02-01" else None
            if alt is not None and (type(alt) not in (int, float) or not isfinite(alt)):
                raise ValueError(e)
            rows[k] = {
                "early_s03": alt,
                "any_known": any(
                    h["estimates"][u]["value"] is not None for u in source.NAMES
                ),
                **{name: m[name] for name in ("permno", "cusip", "reason")},
                "features": {field: m["values"][field] for field in feed.BFIELDS},
                "snapshot": v,
                "status": x["reason"],
            }
        if members.keys() != rows.keys():
            raise ValueError("Усеченный состав")
        ledger.append(
            {
                "start": s,
                "day": e,
                "members": len(rows),
                "early_s03": sum(x["early_s03"] is not None for x in rows.values()),
                "any_known": sum(x["any_known"] for x in rows.values()),
                "known": sum(x["snapshot"] is not None for x in rows.values()),
            }
        )
        yield {"start": s, "day": e, "rows": rows}


def prepare(root, dest):
    repo = HERE.parents[2]
    if root.resolve().is_relative_to(repo):
        raise ValueError("Локальная проекция должна находиться вне репозитория")
    for line in (HERE / "sources.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        if sha256((repo / name).read_bytes()).hexdigest() != digest:
            raise ValueError(name)
    root.mkdir(exist_ok=False, mode=0o700, parents=True)
    dest.mkdir(exist_ok=False, parents=True)
    rows = []
    store(root, "past", past(root.parent / "r128", rows))
    if len(rows) != 359 or sum(x["members"] for x in rows) != 179891:
        raise ValueError("Контроль R128")
    save(dest / "past.csv", rows)
    print(len(rows), sum(x["members"] for x in rows), sum(x["known"] for x in rows))


if __name__ == "__main__":
    prepare(*map(Path, sys.argv[1:]))
