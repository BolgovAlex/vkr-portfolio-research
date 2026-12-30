"""R110 Astra. Расчет по двум опубликованным проекциям TEST"""

from collections import Counter
from collections.abc import Iterator
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
import gzip
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
REVIEW = Path("research/hq_reviews/r110")
REVISION = "d9972a13ce8cf3ef0d4a2895d3c919af515b03db"
DIGEST = "8da8d090c0f0b84643ead4dd4324847221ae6192adc20b5a5f779bb51e06a482"
LAST = 599
STEPS = range(LAST + 1)
HORIZONS = (12, 36, 60)
WINDOW = 60
TARGET = 8


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def checked(path, expected):
    if not path.is_file():
        raise ValueError(f"UNKNOWN {path.name}")
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"STOP sha256/{path.name}")
    return data


def verify(root):
    manifest = checked(root / REVIEW / "astra.sha256", DIGEST)
    for line in manifest.decode("utf-8").splitlines():
        digest, name = line.split("  ", 1)
        checked(root / name, digest)


def records(path, fields) -> Iterator[dict]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != fields:
            raise ValueError("STOP header")
        for r in reader:
            if None in r or None in r.values():
                raise ValueError("STOP row")
            yield {k: (None if v == "" else v if k == "key" else int(v)) for k, v in r.items()}


class Tape:
    """Доступ к готовой версии доходности и зафиксированному на сигнале составу"""

    def __init__(self, root):
        source = root / REVIEW / "shared"
        self.members = {}
        self.versions = {}
        self.keys = tuple(f"X{i:02d}" for i in range(24))
        for r in records(source / "members.csv.gz", ["key", "t", "eligible"]):
            i, t = r["key"], r["t"]
            if (i not in self.keys or t not in STEPS or (i, t) in self.members
                    or r["eligible"] not in (0, 1, None)):
                raise ValueError("STOP members")
            self.members[i, t] = r["eligible"]
        columns = ["key", "end", "asof", "numerator", "denominator"]
        for r in records(source / "returns.csv.gz", columns):
            i, end, u = r["key"], r["end"], r["asof"]
            num, den = r["numerator"], r["denominator"]
            if (i not in self.keys or end not in range(1, LAST + 1) or u not in STEPS
                    or not end <= u <= end + 2 or (i, end, u) in self.versions
                    or (num is None) != (den is None) or (den is not None and den <= 0)):
                raise ValueError("STOP returns")
            self.versions[i, end, u] = None if num is None else Fraction(num, den)
        if len(self.members) != 14_400 or len(self.versions) != 43_056:
            raise ValueError("UNKNOWN coverage")

    def member(self, key, t):
        return self.members[key, t]

    def ret(self, key, end, u):
        if u < end:
            return None
        return self.versions[key, end, min(end + 2, u)]


def freeze(tape, sample, h):
    """На этом этапе нет обращений к меткам или к более поздним версиям"""
    frozen = {}
    counts = []
    for t in STEPS:
        eligible = sum(tape.member(i, t) == 1 for i in tape.keys)
        features = {}
        for i in tape.keys:
            pair = sample(i, t, h, t, tape.member, tape.ret)
            if pair is not None:
                history, label = pair
                if label is not None or len(history) != h:
                    raise ValueError("STOP sample at signal")
                features[i] = history
        frozen[t] = features
        counts.append(dict(t=t, h=h, eligible=eligible, features=len(features),
                           known1=None, known2=None, known3=None, final_known=None))
    return frozen, counts


def windows(tape, frozen, h, steps=STEPS):
    """На u учитываются только признаки с прошлых сигналов и доступные к u метки"""
    rows = []
    for u in steps:
        start = max(0, u - WINDOW)
        potential = max(0, u - max(start, h))
        full = potential == WINDOW
        usable, offered = Counter(), Counter()
        months = 0
        for t in range(start, u):
            present = False
            for i in frozen[t]:
                offered[i] += 1
                if tape.ret(i, t + 1, u) is not None:
                    usable[i] += 1
                    present = True
            months += int(present)
        keys = sorted(i for i, size in usable.items() if size == WINDOW)
        complete = len(keys) if full else None
        rows.append(dict(u=u, h=h, start=start, potential=potential,
                         status="COMPLETE" if full else "INCOMPLETE",
                         rows=sum(usable.values()), months=months, features=sum(offered.values()),
                         full_features=sum(n == WINDOW for n in offered.values()) if full else None,
                         full60=complete, ready8=int(len(keys) >= TARGET) if full else None,
                         keys=keys if full else None))
    return rows


def labels(tape, frozen, counts, h):
    """Диагностика после закрытия панели признаков и расчета окон"""
    totals = Counter()
    by_key = {i: Counter() for i in tape.keys}
    for t, features in frozen.items():
        row = counts[t]
        lags = range(1, min(3, LAST - t) + 1)
        for lag in lags:
            row[f"known{lag}"] = 0
        row["final_known"] = 0
        for i in features:
            tally = by_key[i]
            tally["features"] += 1
            if t == LAST:
                tally["no_interval"] += 1
                continue
            versions = [tape.ret(i, t + 1, t + lag) for lag in lags]
            final = tape.ret(i, t + 1, LAST)
            for lag, value in zip(lags, versions, strict=True):
                if value is not None:
                    row[f"known{lag}"] += 1
                    if t <= LAST - 3:
                        tally[f"common_known{lag}"] += 1
            if t <= LAST - 3:
                tally["common_features"] += 1
            if final is None:
                tally["missing" if t + 3 <= LAST else "censored"] += 1
                continue
            row["final_known"] += 1
            first = next(j for j, v in enumerate(versions) if v is not None)
            tally[f"lag{first + 1}"] += 1
            tally["final_known"] += 1
            tally["changed"] += int(versions[first] != final)
            tally["zero"] += int(final == 0)
            tally["minus_one"] += int(final == -1)
    records_out = []
    fields = ("features", "no_interval", "lag1", "lag2", "lag3", "missing", "censored",
              "final_known", "changed", "zero", "minus_one", "common_features",
              "common_known1", "common_known2", "common_known3")
    for i, c in by_key.items():
        totals.update(c)
        records_out.append(dict(h=h, key=i, **{k: c[k] for k in fields}))
    if (totals["features"] != totals["final_known"] + totals["no_interval"]
            + totals["missing"] + totals["censored"]):
        raise ValueError("STOP label counts")
    return records_out, {k: totals[k] for k in fields}


def runs(rows):
    result = []
    for row in rows:
        if row["ready8"] == 1:
            u = row["u"]
            if not result or result[-1]["last"] + 1 != u:
                result.append(dict(h=row["h"], first=u, last=u, length=1))
            else:
                result[-1]["last"] = u
                result[-1]["length"] += 1
    return result


def report_window(rows):
    complete = [r for r in rows if r["status"] == "COMPLETE"]
    spans = runs(rows)
    longest = max((s["length"] for s in spans), default=0)
    return dict(first_complete=complete[0]["u"], complete=len(complete),
                first_rows=complete[0]["rows"], first_full=complete[0]["full60"],
                always_full=sorted(set.intersection(*(set(r["keys"]) for r in complete))),
                min_rows=min(r["rows"] for r in complete), max_rows=max(r["rows"] for r in complete),
                min_months=min(r["months"] for r in complete),
                min_full=min(r["full60"] for r in complete), max_full=max(r["full60"] for r in complete),
                ready=sum(r["ready8"] for r in complete),
                first_ready=spans[0]["first"] if spans else None,
                longest=longest, longest_ranges=[[s["first"], s["last"]] for s in spans
                                                 if s["length"] == longest])


def example_rows(tape, sample):
    # В примерах указаны оба момента времени, включая даты до исправления и после
    cases = [("X11", 117, (118, 119, 120)), ("X11", 118, (118, 119, 120)),
             ("X11", 119, (119, 120)), ("X10", 121, (122, 123)),
             ("X10", 122, (122, 123, 599)), ("X04", 115, (116, 118, 599)),
             ("X00", 299, (300, 301, 302)), ("X15", 398, (399, 599))]
    rows = []
    for key, t, dates in cases:
        for u in dates:
            pair = sample(key, t, 60, u, tape.member, tape.ret)
            history, label = pair if pair is not None else (None, None)
            rows.append(dict(key=key, t=t, h=60, asof=u, eligible=tape.member(key, t),
                             feature=int(history is not None),
                             historical_mean=sum(history, Fraction()) / 60 if history else None,
                             label=str(label) if label is not None else None))
    return rows


def calculate(root):
    verify(root)
    tape = Tape(root)
    sample = load("samples").sample
    retro = load("retrospect")
    tables = {name: [] for name in ("samples", "windows", "runs", "labels", "bias",
                                    "window_bias", "revisions", "versions", "examples")}
    totals = []
    frozen_by_h = {}
    counts_by_h = {}
    for h in HORIZONS:
        frozen, counts = freeze(tape, sample, h)
        frozen_by_h[h] = frozen
        counts_by_h[h] = counts
        rows = windows(tape, frozen, h)
        tables["windows"].extend(rows)
        tables["runs"].extend(runs(rows))
        totals.append(dict(h=h, **report_window(rows)))

    # Метки и контрольные ошибки не участвуют в отборе на t или проверке ширины на u
    index = {(r["h"], r["u"]): r for r in tables["windows"]}
    versions = retro.versions(tape, LAST)
    for h, total in zip(HORIZONS, totals, strict=True):
        frozen, counts = frozen_by_h[h], counts_by_h[h]
        key_rows, label_counts = labels(tape, frozen, counts, h)
        total.update(label_counts)
        tables["labels"].extend(key_rows)
        tables["samples"].extend(counts)
        for event in versions:
            event[f"feature{h}"] = int(event["key"] in frozen[event["signal"]])
        bias, changed, comparison = retro.diagnose(tape, frozen, h, LAST, sample, windows, report_window)
        for case in bias:
            field = case["error"] + "_full60"
            case["changed_width"] = sum(row[field] != index[h, u]["full60"]
                                        for u, row in comparison.items())
        tables["bias"].extend(bias)
        tables["revisions"].extend(changed)
        for u, row in comparison.items():
            actual = index[h, u]
            tables["window_bias"].append(dict(**row, actual_full60=actual["full60"],
                                              actual_rows=actual["rows"]))
    tables["samples"].sort(key=lambda row: (row["t"], row["h"]))
    tables["windows"].sort(key=lambda row: (row["u"], row["h"]))
    tables["versions"] = [{k: str(v) if type(v) is Fraction else v for k, v in entry.items()}
                          for entry in versions]
    tables["examples"] = example_rows(tape, sample)
    flags = Counter(tape.members.values())
    info = dict(role="astra", revision=REVISION, manifest_sha256=DIGEST, runtime="CPython 3.13",
                membership=dict(eligible=flags[1], excluded=flags[0], unknown=flags[None]),
                inputs=["shared/members.csv.gz", "shared/returns.csv.gz"],
                scope="TEST_ONLY", trading="STOP", training="STOP", market_coverage="UNKNOWN",
                verified_market_years=0, signals=len(STEPS), keys=len(tape.keys),
                lag_counts=dict(Counter(r["change"] for r in versions)),
                target_issues=TARGET, previous_signals=WINDOW,
                units="TEST intervals and issues, returns as fractions of one",
                horizons=totals, bias=[{k: encode(v) for k, v in r.items()} for r in tables["bias"]])
    return tables, info


def encode(value):
    if isinstance(value, Fraction):
        with localcontext() as ctx:
            ctx.prec = 60
            return format(Decimal(value.numerator) / Decimal(value.denominator), ".18f")
    if type(value) is list:
        return json.dumps(value, separators=(",", ":"))
    return value


def main(root, out):
    tables, info = calculate(root)
    chapter = load("chapter").render(tables, info)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: encode(v) for k, v in row.items()})
    (out / "summary.json").write_text(json.dumps(info, ensure_ascii=False, indent=2,
                                                sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(chapter, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
