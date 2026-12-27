"""Входы подготовки R82. Действительная панель и вымышленные условия идут раздельно"""
import csv
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
PANEL = HQ / "r80" / "panel"
SHARED = HQ / "r81" / "shared"
YEARS = ("2019", "2021")


def need(ok):
    if not ok:
        raise ValueError("STOP")


def subset(source, dest):
    with source.open(newline="") as src, dest.open("x", encoding="utf-8", newline="") as out:
        info = csv.DictReader(src)
        writer = csv.DictWriter(out, info.fieldnames, lineterminator="\n")
        writer.writeheader()
        seen = set()
        for row in info:
            if row["year"] in YEARS:
                writer.writerow(row)
                seen.add(row["year"])
        need(seen == set(YEARS))


def test_calendar(year, days, fixture):
    """Только календарные флаги, отдельный искусственный прогноз и целые учебные позиции"""
    trade = [r["date"] for r in days if r["trading"] == "1"]
    signals = [r["date"] for r in days if r["signal"] == "1"]
    need(len(trade) == 253 and len(signals) == 12 and trade[0] == signals[0])
    names = fixture["ids"]
    need(len(names) == len(set(names)) == 17 and fixture["label"] == "SYNTHETIC")
    book, held, frames = {}, {}, {}
    for month, s in enumerate(signals):
        start = trade.index(s)
        end = trade.index(signals[month+1]) if month < 11 else 252
        active = (names[month:] + names[:month])[:16]
        new = {i: 1 + k for k, i in enumerate(active)}
        ids = active + sorted(set(held) - set(active))
        targets = {i: dict(rule="CELL", shares=new.get(i, 0)) for i in ids}
        quotes = {i: 1000 for i in ids}
        book[s] = dict(active=active, marks_cents=quotes, targets=targets,
                       next_session=trade[start+1], end=trade[end])
        for n in range(start+1, end+1):
            d = trade[n]
            entries = []
            if n == start+1:
                if held:
                    i = next(iter(set(held) - set(new)))
                    scheduled = str(date.fromisoformat(d) + timedelta(days=5))
                    entries.append((i, "0.125", scheduled))
                entries.append((active[1], "0", d))
            if n == end:
                scheduled = trade[n+1] if n < 252 else "OUTSIDE"
                entries.append((active[-1], "0.25", scheduled))
            events = [dict(year=year, signal=s, date=d, security_id=i, trading="1",
                           kind="dividends", rows="1", status="CONDITIONAL", cash_usd=amt,
                           ratio="", scheduled=pay) for i, amt, pay in entries]
            frames[d] = dict(signal=s, ids=ids, prices_cents=quotes, events=events)
        held = new
    need(sorted(frames) == trade[1:])
    return dict(label="SYNTHETIC", year=year, template=fixture["document"],
                signals=book, sessions=frames)


def prepare(dest):
    for line in (HERE / "sources.sha256").read_text().splitlines():
        sha, loc = line.split("  ")
        need(sha == sha256((HQ.parents[1] / loc).read_bytes()).hexdigest())
    dest.mkdir()
    for name in ("marks", "events", "calendar"):
        subset(PANEL / (name + ".csv"), dest / (name + ".csv"))
    subset(SHARED / "schedule.csv", dest / "schedule.csv")
    with (dest / "calendar.csv").open(newline="") as f:
        grid = list(csv.DictReader(f))
    initial, later = json.loads((SHARED / "artificial.json").read_bytes())
    example = dict(later, document=initial["document"])
    doc = example["document"]
    need(doc["training_dates"] == [doc["intervals"][0][0], doc["intervals"][-1][0]])
    need(doc["last_train_exit"] == max(t[2] for t in doc["intervals"]) == doc["intervals"][-1][2])
    need(all(a < b < c < "2018-12-31" for a, b, c in doc["intervals"]))
    for year in YEARS:
        payload = test_calendar(year, [r for r in grid if r["year"] == year], example)
        need(doc["last_train_exit"] < min(payload["signals"]))
        out = dest / ("synthetic_" + year + ".json")
        out.write_text(json.dumps(payload, allow_nan=False, sort_keys=True, separators=(",", ":"))+"\n")
    print("MATCH two calendar grids, 24 synthetic signals, 504 synthetic daily inputs")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
