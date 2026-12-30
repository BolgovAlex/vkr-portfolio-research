"""Вторая стадия R112. Только следующие ценовые метки закрепленных ключей."""

import sys
from collections import Counter
from datetime import UTC, datetime, time
from math import isfinite
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frame as f

sys.path.insert(0, str(f.OLD))
from projection import project

LABELS = f.ROOT / "research/stages/s03/feature_release/development_labels.parquet"
META = ["signal_date", "security_id", "label_end_date", "available_at_utc", "status"]
VALUE = "provider_adjusted_return_proxy"
US = ZoneInfo("America/New_York")
END = datetime(2022, 1, 1, tzinfo=UTC)


def reason(status, expected, end, stamp):
    if status not in f.old.OBS:
        return "STATUS"
    if expected is None or end != expected:
        return "END"
    if stamp is None or stamp.utcoffset() is None:
        return "TIME"
    boundary = datetime.combine(end, time(16), tzinfo=US)
    if not boundary < stamp < END:
        return "TIME"
    return "ELIGIBLE"


def extract():
    f.need(pa.__version__ == "21.0.0", "PyArrow")
    calendar = {
        f.old.number(r["signal_date"]): datetime.fromisoformat(r["signal_date"]).date()
        for r in f.read(f.P.parent / "r101/reference/cohorts.csv")
    }
    f.need(str(calendar[600]) == "2021-12-31", "last label")
    result = {}
    for r in f.read(f.P / "frame/thresholds.csv.gz"):
        t, key = int(r["t"]), r["key"]
        f.need(r["signal"] == str(calendar[t]), t)
        result[t, key] = {
            "t": t,
            "key": key,
            "end_expected": calendar[t + 1],
            "end": "",
            "available": "",
            "source": "",
            "state": "NO_ROW",
            "value": "",
        }
    f.need(len(result) == 5591, "keys")
    eligible = []
    seen = set()
    meta = pq.read_table(LABELS, columns=META).to_pylist()
    for r in meta:
        day = r["signal_date"].date()
        t = f.old.number(day.isoformat())
        if not 425 <= t <= 599:
            continue
        key = t, f.old.code(r["security_id"])
        if key not in result:
            continue
        f.need(key not in seen and day == calendar[t], ("key", key))
        seen.add(key)
        end = r["label_end_date"]
        end = end.date() if end is not None else None
        stamp = r["available_at_utc"]
        state = reason(r["status"], calendar[t + 1], end, stamp)
        row = result[key]
        row.update(
            end=end if end and end.year <= 2021 else "",
            available=stamp.isoformat()
            if stamp and stamp.utcoffset() is not None and stamp < END
            else "",
            source=r["status"],
            state=state,
        )
        if state == "ELIGIBLE":
            eligible.append(((day.isoformat(), r["security_id"]), key))
    values = project(LABELS, [pair for pair, _ in eligible], VALUE)
    for pair, key in eligible:
        v = values[pair]
        if v is None or not isfinite(v):
            result[key]["state"] = "VALUE"
        else:
            result[key].update(value=v, state="KNOWN")
    return [result[k] for k in sorted(result)]


def main(dest):
    f.check("inputs.sha256")
    f.check("fixed.sha256")
    data = extract()
    dest.mkdir()
    f.save(dest / "outcomes.csv", data)
    print("MATCH", len(data), dict(Counter(row["state"] for row in data)))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
