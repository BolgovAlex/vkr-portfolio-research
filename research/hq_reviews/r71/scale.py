"""Шкала М04. Только опубликованные уровни. Рыночные счета не читаются"""
from collections import defaultdict
import csv
from datetime import date
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
BASE = "1358088f23896d74c70a446abfb5559f983ca302"
GRANT = "9753646b157e6a8bfd5e1ad2052adce0e1f98db3"
BLOBS = {
    "formula": ("research/algorithm_growth/annual_joint_caps/price_model.py", "f22148a070cb46b48313102bfd747a944b59605e"),
    "calibration": ("research/algorithm_growth/annual_joint_caps/calibration.json", "3467bcdc6cfa0f7905cb2ab7393a326258702698"),
    "protocol": ("research/s09_conditional_path_2020/annual_forecast_pair/protocol.json", "c214c39e6f30eef1fefa1f17e9b2d848f3fc9508"),
    "index": ("data/release_v1/market_inputs/benchmark_daily.csv", "faccca91c6ce8d4ed8a1875a8f8ff939eabcd128"),
    "schedule": ("research/hq_reviews/r59/kit/schedule.json", "13bb9350532ea755f3d7721cf0f21c2f24faee46"),
}
DIGESTS = {
    "formula": "c48fb510e2f1c97545fa8ea55d551728aaa05fa1b3efd1f6cb2fe63308b9f864",
    "calibration": "13c70f3768e0f6b3f8f729700bb1cd29eb001296865e7cbc2edb732e2133bb85",
    "index": "907c321eccb99865784779d3776e6e69718456b877464d7933b1c858a5bf2f01",
    "schedule": "5811f3f774ee3fdc92be80b319434a1eb637ec91e572e15f5948edf5833becb6",
}


def need(ok, label):
    if not ok:
        raise ValueError(label)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=HERE)


def inputs():
    raw = {}
    for key, (name, blob) in BLOBS.items():
        need(git("rev-parse", BASE + ":" + name).decode().strip() == blob, key)
        raw[key] = git("cat-file", "blob", blob)
        if key in DIGESTS:
            need(sha256(raw[key]).hexdigest() == DIGESTS[key], key)
    plan = json.loads(raw["protocol"])
    benchmark = plan["pinned_inputs"]["benchmark"]
    need(plan["price_model_sha256"] == DIGESTS["formula"] and
         plan["calibration_sha256"] == DIGESTS["calibration"] and
         benchmark["path"] == BLOBS["index"][0] and benchmark["sha256"] == DIGESTS["index"], "link")
    return raw


def calendar(rows):
    by_key = defaultdict(list)
    need([r["slot"] for r in rows] == list(range(1, 73)), "slots")
    for r in rows:
        by_key[r["path"], r["model"]].append((r["signal"], r["days"]))
    need(set(by_key) == {(p, m) for p in ("nominal", "zero") for m in "HBM"}, "paths")
    windows = by_key["nominal", "H"]
    need(len(windows) == 12 and all(v == windows for v in by_key.values()), "windows")
    days = ["2019-12-31"]
    signals, sessions = [], []
    for signal, block in windows:
        need(signal == days[-1] and block, "join")
        signals.append(signal)
        sessions.append(block[0])
        days.extend(block)
    need(days[-1] == "2020-12-30" and len(days) == 253 and sorted(set(days)) == days, "calendar")
    return days, signals, sessions


def native(data, days):
    allowed = {d.encode("ascii") for d in days}
    it = iter(data.splitlines())
    need(next(it).split(b",")[:3] == [b"date", b"close_provider", b"adjusted_close"], "columns")
    result = {}
    for row in it:
        if row.partition(b",")[0] not in allowed:
            continue
        fields = next(csv.reader([row.decode("ascii")], strict=True))
        need(fields[0] not in result, "duplicate")
        result[fields[0]] = Decimal(fields[2])
    need(list(result) == days, "selection")
    return list(result.values())


def normalized(days, a, levels):
    need(len(a) == len(levels) == len(days) and levels[0] == 1, "origin")
    need(all((isinstance(v, Fraction) or Decimal(v).is_finite()) and v > 0 for v in a + levels), "positive")
    rows = []
    for day, value, level in zip(days, a, levels, strict=True):
        base = Fraction(value) / Fraction(a[0])
        scale = Fraction(level) / base
        need(scale > 0, "scale")
        rows.append((day, str(value), str(level), str(base), str(scale)))
    return rows


def prepare(raw):
    days, signals, sessions = calendar(json.loads(raw["schedule"]))
    cfg = json.loads(raw["calibration"], parse_float=Decimal)
    need(cfg["benchmark_sha256"] == DIGESTS["index"], "calibration source")
    regimes = cfg["regimes"]
    need([r["id"] for r in regimes] == [0, 1, 2], "order")
    need([r["weight"] for r in regimes] == ["1/9", "4/9", "4/9"], "mass")
    a = native(raw["index"], days)
    out, summary = [], []
    for r in regimes:
        j = r["id"]
        need(date.fromisoformat(r["from"]) < date.fromisoformat(r["through"]) < date.fromisoformat(days[0]), "donor")
        levels = r["levels"]
        full = normalized(days, a, levels)
        for end in signals + sessions:
            n = days.index(end) + 1
            need(normalized(days[:n], a[:n], levels[:n]) == full[:n], "prefix")
        need(all(Fraction(x[-1]) == 1 for x in normalized(days, a,
             [Fraction(value) / Fraction(a[0]) for value in a])), "identity")
        for t, row in enumerate(full):
            out.append((j, r["weight"], t, *row, int(row[0] in signals), int(row[0] in sessions)))
        scales = [Fraction(x[-1]) for x in full]
        summary.append({"regime": j, "mass": r["weight"], "from": r["from"], "through": r["through"],
                        "levels": len(full), "prefixes": 24, "terminal": str(levels[-1]),
                        "min_scale": str(min(scales)), "max_scale": str(max(scales)),
                        "last_scale": str(scales[-1])})
    return out, summary


def main(folder):
    raw = inputs()
    rows, summary = prepare(raw)
    folder.mkdir(exist_ok=False, parents=True)
    data = folder / "scale.csv"
    with data.open("x", encoding="ascii", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow("regime,mass,t,date,adjusted_close,donor_level,native_level,scale,signal,next_close".split(","))
        writer.writerows(rows)
    info = {"base": BASE, "grant": GRANT, "objects": {k: {"path": path, "blob": blob,
            "sha256": sha256(raw[k]).hexdigest()} for k, (path, blob) in BLOBS.items()},
            "summary": summary, "scale_sha256": sha256(data.read_bytes()).hexdigest(),
            "security_price_application": "NOT_GRANTED", "account_runs": 0}
    (folder / "summary.json").write_text(json.dumps(info, indent=2, sort_keys=True) + "\n", encoding="ascii")
    print("MATCH 759 rows, 72 prefixes, 0 accounts")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
