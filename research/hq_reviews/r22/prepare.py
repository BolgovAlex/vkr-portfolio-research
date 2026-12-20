"""Входы по ролям R22 без исходов будущей сессии в папках выбора цели"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import packets

R21 = HERE.parent / "r21"
MARKET = R21 / "market"
OLD = HERE.parent / "r20/prefix"
PREFIX = R21 / "results/sol_2/output/prefix"
DAYS = ("2019-12-31", "2020-01-31")
ROLES = ("sol_1", "astra", "terra_a", "terra_b", "sol_2")


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def write(path, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def decision(role, root):
    for model in ("M" if role == "sol_1" else "HB"):
        for day in DAYS:
            dest = root / (model+"_"+day)
            dest.mkdir()
            for f in ("state.csv", "holdings.csv"):
                write(dest/f, [r for r in read(PREFIX/f) if (r["model"], r["signal"]) == (model, day)])
            marks = read(MARKET/day/"marks.csv")
            if role == "sol_1":
                for m in marks:
                    del m["next_session"]
            write(dest/"marks.csv", marks)
            forecast = json.loads((MARKET/day/"forecast.json").read_text(encoding="utf-8"))
            source = "boosted_market" if model == "B" else "history"
            forecast["forecasts"] = {source:forecast["forecasts"][source]}
            (dest/"forecast.json").write_text(json.dumps(forecast, sort_keys=True,
                separators=(",",":"), allow_nan=False)+"\n", encoding="utf-8")


def booked(role, dest, end):
    dest.mkdir()
    dates = [r for r in read(OLD/"calendar.csv") if r["date"] <= end]
    signals = [d for d in DAYS if d < end]
    sessions = [r["date"] for r in dates]
    groups = [dict(model=m, signal=d, execution=sessions[sessions.index(d)+1])
              for d in signals for m in "HBM"]
    orders = [r for r in read(OLD/"archive_orders.csv") if r["execution"] <= end]
    # Опись из независимого расписания, до цен и переводов
    write(dest/"packets.csv", packets.seal(groups, orders))
    write(dest/"orders.csv", orders)
    write(dest/"calendar.csv", dates)
    if role == "terra_a":
        write(dest/"holdings.csv", [r for r in read(PREFIX/"holdings.csv") if r["signal"] in signals])
    else:
        write(dest/"fills.csv", [r for r in read(OLD/"archive_fills.csv") if r["execution"] <= end])
    if role == "sol_2":
        write(dest/"expected_cost.csv", [r for r in read(OLD/"expected_cost.csv") if r["execution"] <= end])
        write(dest/"events.csv", [r for r in read(R21/"all_events.csv") if r["date"] <= end])
        write(dest/"marks.csv", [r for d in DAYS for r in read(MARKET/d/"marks.csv")])
        write(dest/"closes.csv", [r for d in signals for r in read(MARKET/d/"closes.csv")])
        write(dest/"planned_dates.csv", [dict(origin=r["date"], security_id=r["security_id"],
              scheduled_date=r["scheduled_date"]) for d in signals for r in read(MARKET/d/"events.csv")])
    else:
        for day in signals:
            folder = dest/"market"/day
            folder.mkdir(parents=True)
            if role == "terra_a":
                shutil.copyfile(MARKET/day/"marks.csv", folder/"marks.csv")
                next_day = sessions[sessions.index(day)+1]
                write(folder/"closes.csv", [r for r in read(MARKET/day/"closes.csv") if r["date"] == next_day])
            else:
                shutil.copyfile(MARKET/day/"events.csv", folder/"events.csv")


def prepare(role, out):
    out.mkdir()
    if role in ("astra", "sol_1"):
        decision(role, out)
    else:
        booked(role, out/"prefix", DAYS[1])
        booked(role, out/"full", "2020-02-03")
    return [dict(role=role, file=p.relative_to(out).as_posix(), sha256=hashlib.sha256(p.read_bytes()).hexdigest())
            for p in sorted(out.rglob("*")) if p.is_file()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=ROLES)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    expected = [r for r in read(HERE/"kit.csv") if r["role"] == args.role]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)/"inputs"
        if prepare(args.role, work) != expected:
            raise ValueError(("STOP", args.role, "source or input mismatch"))
        shutil.copytree(work, args.output)
    print("PASS", args.role, len(expected), "files")


if __name__ == "__main__":
    main()
