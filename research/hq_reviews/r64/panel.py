"""Входы статических сравнений. Отметка и следующее закрытие сохраняются раздельно"""
import csv
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]


def rows(file):
    with file.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def cents(raw):
    p = Decimal(raw) * 100
    assert 0 < p == int(p)
    return int(p)


def build(out):
    manifest = {ROOT / r["path"]: r["sha256"] for r in rows(HQ / "r58/inputs/manifest.csv")}

    def locked(name):
        p = HQ / "r25" / name
        assert sha256(p.read_bytes()).hexdigest() == manifest[p]
        return rows(p)

    calendar = locked("inputs/windows.csv")
    active = {(r["signal"], r["security_id"]): r for r in locked("inputs/universe.csv")
              if r["active"] == "1"}
    quotes = locked("results/sol_1/output/marks.csv")
    executions = locked("results/terra_a/execution.csv")
    marks = {(r["signal"], r["security_id"]): r for r in quotes}
    daily = {(r["signal"], r["date"], r["security_id"]): r for r in executions}
    assert len(marks) == len(quotes) and len(daily) == len(executions)
    assert len(calendar) == 12 and len(active) == 192
    out.mkdir()
    with (out / "signals.csv").open("w", newline="") as first, (out / "next.csv").open("w", newline="") as second:
        before = csv.writer(first, lineterminator="\n")
        after = csv.writer(second, lineterminator="\n")
        before.writerow(["signal", "security_id", "ordinal", "mark_cents"])
        after.writerow(["signal", "security_id", "date", "status", "close_cents"])
        for w in calendar:
            s, day = w["signal"], w["execution"]
            month = sorted(k for k in active if k[0] == s)
            assert len(month) == 16
            for i, key in enumerate(month, start=1):
                q = marks[key]
                assert q["active"] == q["nominal_mark_admitted"] == "1"
                assert q["ordinal"] == active[key]["ordinal"] == str(i)
                assert q["next_session"] == q["source_next_session"] == day
                assert q["signal_at_utc"] == s + "T23:00:00+00:00"
                assert q["admission"] == "CONDITIONAL" and q["mark_status"] == "conditional_nominal_close"
                before.writerow([*key, i, cents(q["mark_usd"])])
                price = daily[s, day, key[1]]
                admitted = price["admissible"]
                value = cents(price["admissible_close_usd"]) if admitted == "OK" else ""
                after.writerow([*key, day, admitted, value])


if __name__ == "__main__":
    build(Path(sys.argv[1]))
