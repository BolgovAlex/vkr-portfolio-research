"""Две зафиксированные очереди до чтения первичных значений."""

import csv
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
SOURCES = {
    "prices": HQ / "r85/results/sol_4/output/gaps.csv",
    "events": HQ / "r85/results/sol_3/output/events.csv",
    "priority": HQ / "r85/acceptance/output/overlap.csv",
}
KEY = "year signal date security_id".split()


def require(ok):
    if not ok:
        raise ValueError("STOP")


def rows(kind):
    with SOURCES[kind].open(encoding="utf-8", newline="") as inp:
        return list(csv.DictReader(inp, strict=True))


def key(row):
    return tuple(row[k] for k in KEY)


def build():
    priority = {key(r) for r in rows("priority")}
    out = {}
    for src in ("prices", "events"):
        for r in rows(src):
            if src == "events" and r["unsupported"] != "1":
                continue
            k = key(r)
            kind = r["phase"] if src == "prices" else r["kind"]
            focus = "1" if k in priority and kind != "MARK" else "0"
            if src == "prices":
                require(r["price_possible"] == focus and r["missing"] == "1")
            else:
                require(
                    r["phase"] == "CLOSE" and r["incoming_possible"] == focus and r["source_rows"] == "1"
                )
            require(k + (kind,) not in out)
            out[k + (kind,)] = (focus, r["reason"] if src == "prices" else "EVENT")
    require(len(priority) == 20 and len(out) == 464)
    require(
        all(
            out[k + ("CLOSE",)] == ("1", "BASIS") and out[k + ("dividends",)] == ("1", "EVENT")
            for k in priority
        )
    )
    return [k + v for k, v in sorted(out.items())]


def serialize():
    return (
        "year,signal,date,security_id,kind,focus,reason\n" + "".join(",".join(r) + "\n" for r in build())
    ).encode()


if __name__ == "__main__":
    data = serialize()
    with (HERE / "queue.csv").open("xb") as f:
        f.write(data)
    print(hashlib.sha256(data).hexdigest())
