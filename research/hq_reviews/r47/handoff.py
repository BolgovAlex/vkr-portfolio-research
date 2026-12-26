"""Общие входы R47. Только ранее закрепленный архив и состав будущего запроса"""
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ, ROOT = HERE.parent, HERE.parents[2]
A, B, C = "2019-12-31", "2020-01-31", "2020-02-28"
FILES = ["r20/prefix/archive_orders.csv", "r34/results/terra_b/output/prior.csv",
         "r21/market/manifest.csv", "r21/all_events.csv",
         "r21/results/terra_a/fills.csv", "r21/results/sol_2/output/expected_daily.csv",
         "r43/inputs/tickets.csv", "r45/results/sol_3/output/rights.csv",
         "r45/results/sol_4/output/requests.csv", "r45/results/sol_3/output/event_coverage.json",
         "r45/results/sol_2/output/blockers.csv"] + [
         f"r21/market/{signal}/{kind}.csv" for signal in (A, B) for kind in ("events", "marks")]


def save(path, rows):
    with path.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def read(path):
    with (HQ/path).open(encoding="utf-8", newline="") as inp:
        return list(csv.DictReader(inp))


def digest(path):
    return sha256((HQ/path).read_bytes()).hexdigest()


def roster(ids):
    return sha256(json.dumps(sorted(ids), separators=(",", ":")).encode()).hexdigest()


def main(dest):
    dest.mkdir(parents=True, exist_ok=False)
    kit = [dict(path=(HQ/p).relative_to(ROOT).as_posix(), sha256=digest(p)) for p in sorted(FILES)]
    m = {r["file"]: r["sha256"] for r in read("r21/market/manifest.csv")}
    ids = {}
    for signal in (A, B):
        for kind in ("marks", "events"):
            file = f"{signal}/{kind}.csv"
            if digest("r21/market/"+file) != m[file]:
                raise ValueError(file)
        rows = read(f"r21/market/{signal}/marks.csv")
        ids[signal] = {r["security_id"] for r in rows}
        if len(rows) != len(ids[signal]) or {r["signal"] for r in rows} != {signal}:
            raise ValueError(signal)
    t = read("r43/inputs/tickets.csv")
    rights = read("r45/results/sol_3/output/rights.csv")
    prices = read("r45/results/sol_4/output/requests.csv")
    ids[C] = {r["security_id"] for r in t+rights}
    if not {r["security_id"] for r in prices} <= ids[C] or [len(ids[s]) for s in (A, B, C)] != [16, 22, 24]:
        raise ValueError("universe")
    day = read("r21/results/sol_2/output/expected_daily.csv")
    dates = sorted({r["date"] for r in day})
    if (len(day) != 69 or len(dates) != 23 or dates[0] != A or dates[-2:] != [B, "2020-02-03"] or
            {(r["book"], r["date"]) for r in day} != {(b, d) for b in "HBM" for d in dates}):
        raise ValueError("calendar")
    frames = []
    for d in dates[1:]+["2020-03-02"]:
        s = A if d <= B else B if d <= "2020-02-03" else C
        frames.append(dict(date=d, signal=s, scope="PREPARATION_ONLY" if s == C else "ARCHIVE_R21",
                           universe_count=len(ids[s]), universe_sha256=roster(ids[s])))
    query = json.loads((HQ/"r45/results/sol_3/output/event_coverage.json").read_bytes())["current"]
    if query["event_coverage"] != "UNKNOWN" or query["authorization"] != "NOT_GRANTED" or \
            query["boundary"] != frames[-1]["date"] or query["price_reads"] != 0:
        raise ValueError("admission")
    save(dest/"kit.csv", kit)
    save(dest/"frames.csv", frames)
    print("MATCH 15 inputs, 22 archived sessions, 1 blocked request, 16/22/24 issues")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
