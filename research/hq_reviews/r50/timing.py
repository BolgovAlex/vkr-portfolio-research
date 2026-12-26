"""Сравнение NAV на закрытии с доступными деньгами следующего открытия"""
import csv
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
INPUT = HQ/"r49/inputs"
SCOPE = "SYNTHETIC_ONLY"
MODELS = "HBM"
CALENDARS = "REGULAR", "GAP"


def require(ok, *msg):
    if not ok:
        raise ValueError("STOP", *msg)


def sources():
    for line in (INPUT/"handoff.sha256").read_text().splitlines():
        digest, name = line.split()
        require(sha256((ROOT/name).read_bytes()).hexdigest() == digest, name)
    seed, tape, examples = (json.loads((INPUT/(name+".json")).read_bytes())
                            for name in ("seed", "tape", "examples"))
    require(seed["scope"] == SCOPE and seed["submission"] == "STOP" and
            seed["market"] == "NOT_GRANTED" and len(tape) == 5 and tape.keys() == examples.keys(), "scope")
    return seed, tape, examples


def save(name, rows):
    with name.open("x", encoding="utf-8", newline="") as out:
        wr = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        wr.writeheader()
        wr.writerows(rows)


def reference(seed, tape, examples):
    rows = {}
    for case, days in sorted(tape.items()):
        for m, book in seed["books"].items():
            e = examples[case][m]
            old = sum(r["amount"] for r in book["rights"])
            net = book["cash"] - e["debit"]
            sale = e["proceeds"]
            require(e["scope"] == SCOPE and net >= 0 and sale >= 0, m, case)
            for t, day in enumerate(days):
                require(day["t"] == t and day["case"] == case and day["scope"] == SCOPE, t, case)
                equity = sum(day["marks"][s]*q*10_000 for s,q in e["after"].items() if q)
                acquired = old + sum(e["grant"][:t+1])
                paid = sum(e["pay"][:t+1])
                for name in CALENDARS:
                    unlock = 3 if name == "REGULAR" else 4
                    released = sale if t == unlock else 0
                    pending = sale if t < unlock else 0
                    opening = book["cash"] if t == 0 else net + sum(e["pay"][:t]) + sale - pending
                    row = dict(opening=opening, released=released, cash=net+paid+sale-pending,
                               pending=pending, rights=acquired-paid, equity=equity,
                               nav=net+sale+acquired+equity)
                    require(min(row.values()) >= 0, case, m, t)
                    rows[case, name, m, t] = row
    require(len(rows) == 150, "days")
    return rows


def compare(rows):
    cross, clocks = [], []
    for case in sorted({k[0] for k in rows}):
        for t in range(1,5):
            for a,b in combinations(MODELS,2):
                change = {}
                for name in CALENDARS:
                    def at(m, offset, metric):
                        return rows[case, name, m, t+offset][metric]
                    nav_gap = at(a,-1,"nav") - at(b,-1,"nav")
                    left, right = at(a,0,"opening"), at(b,0,"opening")
                    gap = left-right
                    sign = nav_gap*gap
                    label = "OPPOSITE" if sign < 0 else "SAME" if sign > 0 else "TIE"
                    bounds = sorted([left, right]) if sign < 0 else ["NA","NA"]
                    cross.append(dict(case=case, calendar=name, t_open=t, pair=a+"-"+b,
                                      prior_nav_gap_micro=nav_gap, opening_gap_micro=gap,
                                      order=label, lower_exclusive_micro=bounds[0],
                                      upper_inclusive_micro=bounds[1], scope=SCOPE))
                    change[name] = gap, nav_gap
                x, y = (change[k][0] for k in CALENDARS)
                d = rows[case,"REGULAR",a,0]["pending"]-rows[case,"REGULAR",b,0]["pending"]
                require(x-y == (d if t == 3 else 0) and change["REGULAR"][1] == change["GAP"][1],
                        case, a, b, t)
                if t == 3:
                    clocks.append(dict(case=case, pair=a+"-"+b, regular_gap_micro=x,
                                       gap_calendar_gap_micro=y, proceeds_gap_micro=d,
                                       strict_flip=int(x*y < 0), tie_changed=int((x==0)!=(y==0)), scope=SCOPE))
    require(len(cross) == 120 and len(clocks) == 15, "pairs")
    return cross, clocks


def run(dest):
    rows = reference(*sources())
    cross, clocks = compare(rows)
    dest.mkdir()
    save(dest/"next_open.csv", cross)
    save(dest/"settlement.csv", clocks)
    print("MATCH 150 test states, 120 next openings and 15 paired D3 differences")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
