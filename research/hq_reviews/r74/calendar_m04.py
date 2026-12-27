"""Опись мест и дат опыта М04 без команд и счетов"""
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
SOURCE = HQ / "r71"
IDENTITY = "US_2020_M04_JOINT_01"


def rows(f):
    with (SOURCE / f).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def require(ok, label):
    if not ok:
        raise ValueError(label)


def calendar():
    windows = rows("layout/windows.csv")
    sessions = rows("layout/sessions.csv")
    days = [x["date"] for x in sessions]
    require(len(windows) == 12 and len(days) == 252 and days == sorted(set(days)), "scope")
    first = windows[0]["signal"]
    require(first == "2019-12-31" and days[-1] == "2020-12-30", "endpoints")
    previous, seen = first, []
    for win in windows:
        dates = [row["date"] for row in sessions if row["signal"] == win["signal"]]
        require(previous == win["signal"] < dates[0] == win["execution"] and
                len(dates) == int(win["sessions"]) and dates[-1] == win["end"], "window")
        previous = win["end"]
        seen.extend(dates)
    require(seen == days and days[20:22] == ["2020-01-31", "2020-02-03"], "prefix")
    factors = rows("factors/scale.csv")
    require(len(factors) == 3*253, "factor count")
    for mode, mass in enumerate(("1/9", "4/9", "4/9")):
        subset = [r for r in factors if r["regime"] == str(mode)]
        require([r["date"] for r in subset] == [first]+days and
                all(r["mass"] == mass for r in subset), "factor calendar")
    return windows


def schedule():
    windows = calendar()
    result = []
    for mode in range(3):
        for stage, count in (("prefix", 2), ("year", 12)):
            for model in "HBM":
                for i, w in enumerate(windows[:count], 1):
                    end = w["execution"] if stage == "prefix" and i == 2 else w["end"]
                    length = 1 if end == w["execution"] else int(w["sessions"])
                    result.append(dict(slot=len(result)+1, regime=mode, stage=stage, model=model,
                                       window=i, signal=w["signal"], execution=w["execution"],
                                       end=end, transitions=length, authorization="NOT_GRANTED"))
    require(Counter(x["model"] for x in result) == {"H":42, "B":42, "M":42}, "model count")
    require(Counter(x["stage"] for x in result) == {"prefix":18, "year":108}, "stage count")
    for stage, size in (("prefix",22), ("year",252)):
        totals = Counter()
        for r in result:
            if r["stage"] == stage:
                totals[r["regime"], r["model"]] += r["transitions"]
        require(len(totals) == 9 and set(totals.values()) == {size}, "transitions")
    return result


def main(dest):
    pins = {}
    for path in ("r71/layout/windows.csv","r71/layout/sessions.csv","r71/factors/scale.csv",
                 "r72/prices/prices.csv","r72/prices/manifest.json","r72/role.sha256",
                 "r74/M04_PROTOCOL.md","r74/M04_PREPARATION.md"):
        pins[path] = sha256((HQ / path).read_bytes()).hexdigest()
    roster = schedule()
    dest.mkdir()
    with (dest/"calendar.csv").open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(roster[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(roster)
    info = dict(project=IDENTITY, budget_granted=0, sha256=pins,
                calendar_sha256=sha256((dest/"calendar.csv").read_bytes()).hexdigest())
    (dest/"inputs.json").write_text(json.dumps(info, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    print("MATCH 18 prefix and 108 year slots, 0 commands granted")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
