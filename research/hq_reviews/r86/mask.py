"""Маски по одной дневной цене и две простые оценки на сетке R80."""

import csv
import hashlib
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
KEY = "year signal date security_id".split()
BASE = KEY + "focus original event_rows close_cents prev_cents sum5_cents".split()
SCORE = (
    "year sample method known available common mae_bp p50_bp p95_bp max_bp above100 mean_signed_bp".split()
)


def require(ok):
    if not ok:
        raise ValueError("STOP")


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, strict=True))


def write(path, rows, keys):
    with path.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, keys, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def load():
    pins = HQ / "r85/sol_4.sha256"
    for pair in pins.read_text().splitlines():
        s, p = pair.split("  ", 1)
        if p.startswith(("research/hq_reviews/r80/panel/closes_", "research/hq_reviews/r82/shared/")):
            require(hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == s)
    q = HERE / "queue.csv"
    require(
        hashlib.sha256(q.read_bytes()).hexdigest()
        == "5032b17390141055d43172e12224369ad2eaffc96adf22e616cbcca0be2485bf"
    )
    gaps = {tuple(r[k] for k in KEY): r["focus"] for r in read(q) if r["kind"] == "CLOSE"}
    shared = HQ / "r82/shared"
    sessions = defaultdict(list)
    for r in read(shared / "calendar.csv"):
        if r["trading"] == "1":
            sessions[r["year"]].append(r["date"])
    schedule = {}
    for r in read(shared / "schedule.csv"):
        y, s = r["year"], r["signal"]
        days = [d for d in sessions[y] if s < d <= r["end"]]
        require(days[0] == r["next_session"] and days[-1] == r["end"] and days == sorted(set(days)))
        schedule[y, s] = days
    marks = read(shared / "marks.csv")
    anchors = {(r["year"], r["signal"], r["security_id"]): r for r in marks}
    tape = defaultdict(dict)
    for y in ("2019", "2021"):
        for r in read(HQ / "r80/panel" / f"closes_{y}.csv"):
            k = y, r["signal"], r["security_id"]
            require(r["year"] == y and r["date"] not in tape[k])
            tape[k][r["date"]] = r
    require(
        len(anchors) == len(marks) == 856
        and set(anchors) == set(tape)
        and len(schedule) == 24
        and len(gaps) == 408
    )
    out = []
    for k, raw in sorted(anchors.items()):
        y, s, i = k
        dates = schedule[y, s]
        require(sorted(tape[k]) == dates)
        history = [price(raw)]
        for d in dates:
            r = tape[k][d]
            idx = y, s, d, i
            past = estimates(history)
            truth = price(r)
            require((truth is None) == (idx in gaps))
            out.append(
                dict(zip(KEY, idx, strict=True))
                | dict(
                    focus=gaps.pop(idx, ""),
                    original=r["status"],
                    event_rows=r["event_rows"],
                    close_cents=truth,
                    prev_cents=past[0],
                    sum5_cents=past[1],
                )
            )
            history.append(truth)
    require(not gaps and len(out) == 18085 and sum(r["focus"] == "1" for r in out) == 20)
    return sorted(out, key=lambda r: tuple(r[k] for k in KEY))


def price(r):
    if r["status"] == "CONDITIONAL":
        require(r["cents"].isdigit() and int(r["cents"]) > 0)
        return int(r["cents"])
    require(r["cents"] == "")
    return None


def estimates(history):
    return history[-1], sum(history[-5:]) if len(history) >= 5 and None not in history[-5:] else None


def fmt(x):
    return f"{float(x):.6f}"


def scores(data):
    known = [r for r in data if r["close_cents"] is not None]
    require(len(known) == 17677 and sum(int(r["event_rows"]) > 0 for r in known) == 246)
    for year in ("2019", "2021", "BOTH"):
        for sample in ("ALL", "EVENT", "NO_EVENT"):
            group = [
                r
                for r in known
                if year in ("BOTH", r["year"])
                and (sample == "ALL" or (sample == "EVENT") == (int(r["event_rows"]) > 0))
            ]
            common = [r for r in group if r["sum5_cents"] is not None and r["prev_cents"] is not None]
            for method, col, mult in [("PREV", "prev_cents", 1), ("MEAN5", "sum5_cents", 5)]:
                signed = [10000 * (Fraction(r[col], mult * r["close_cents"]) - 1) for r in common]
                ab = sorted(map(abs, signed))
                n = len(ab)
                score = dict(
                    year=year,
                    sample=sample,
                    method=method,
                    known=len(group),
                    available=sum(r[col] is not None for r in group),
                    common=n,
                )
                if n:
                    score.update(
                        mae_bp=fmt(mean(ab)),
                        p50_bp=fmt(ab[(n - 1) // 2]),
                        p95_bp=fmt(ab[(95 * n - 1) // 100]),
                        max_bp=fmt(ab[-1]),
                        above100=sum(x > 100 for x in ab),
                        mean_signed_bp=fmt(mean(signed)),
                    )
                else:
                    score.update({k: "UNKNOWN" for k in SCORE[6:]})
                yield score


def main(folder):
    data = load()
    result = list(scores(data))
    folder.mkdir()
    write(folder / "masked.csv", data, BASE)
    write(folder / "errors.csv", result, SCORE)
    print(len(data), len(result))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
