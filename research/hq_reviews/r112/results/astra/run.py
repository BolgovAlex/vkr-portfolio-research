"""R112 Astra. Оценка зафиксированных вероятностей без пересчета прогнозов"""

from collections import Counter
import csv
from datetime import date, datetime, time, timezone
from fractions import Fraction
import gzip
from hashlib import sha256
import importlib.util
from itertools import combinations
import json
from math import isfinite
from pathlib import Path
import sys
from zoneinfo import ZoneInfo


HERE = Path(__file__).resolve().parent
REVIEW = Path("research/hq_reviews/r112")
REVISION = "a0c04a8bc9978f63d00a3e11e673275a54c4836a"
DIGEST = "d37f757fcf2d320fa4eb3d8d94325a8e6057af0ccd9e912f094111c569be90a8"
DATES = range(425, 600)
GROUPS = ("FIRST", "LAST")
K = (3, 6, 12)
OTHERS = ("IND", "SHIFT", "SORT")
PAIRS = tuple(combinations(range(16), 2))
NY = ZoneInfo("America/New_York")
END = datetime(2022, 1, 1, tzinfo=timezone.utc)
SOURCES = ("observed_archive_proxy", "observed_saved_snapshot_proxy")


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


def value(text):
    v = float(text)
    if not isfinite(v):
        raise ValueError("STOP nonfinite")
    return v


def utc(text):
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError("STOP naive time")
    return dt.astimezone(timezone.utc)


def observation(row, expected):
    """Проверка уже присвоенного статуса исхода, без поиска замен"""
    if row["end_expected"] != expected:
        raise ValueError("STOP expected end")
    if row["state"] != "KNOWN":
        if row["state"] not in ("STATUS", "END", "TIME", "VALUE", "NO_ROW") or row["value"] != "":
            raise ValueError("STOP missing outcome")
        return None
    if row["source"] not in SOURCES or row["end"] != expected:
        raise ValueError("STOP source or end")
    close = datetime.combine(date.fromisoformat(expected), time(16), NY)
    if not close < utc(row["available"]) < END:
        raise ValueError("STOP availability")
    return value(row["value"])


def inputs(folder):
    slots = {(t, g, k): {} for t in DATES for g in GROUPS for k in K}
    calendar = {}
    membership = {}
    needed = set()
    with gzip.open(folder / "frame/thresholds.csv.gz", "rt", encoding="utf-8", newline="") as file:
        for r in csv.DictReader(file):
            t, g, k = int(r["t"]), r["group"], int(r["k"])
            i, key, hits = int(r["slot"]), r["key"], int(r["hits"])
            group = slots.get((t, g, k))
            if (group is None or i in group or not 0 <= i < 16 or not key or not k <= hits <= 60):
                raise ValueError("STOP threshold key")
            stamp = r["signal"], utc(r["cutoff"])
            if calendar.setdefault(t, stamp) != stamp or date.fromisoformat(stamp[0]) != stamp[1].date():
                raise ValueError("STOP signal")
            if membership.setdefault((t, g, i), key) != key:
                raise ValueError("STOP membership")
            group[i] = key, value(r["threshold"]), hits
            needed.add((t, key))
    if len(needed) != 5591 or any(len({s[0] for s in group.values()}) != 16 for group in slots.values()):
        raise ValueError("STOP panel")
    signals = {t: calendar[t][0] for t in DATES}
    if list(signals.values()) != sorted(set(signals.values())):
        raise ValueError("STOP order")

    pairs = {key: {} for key in slots}
    with gzip.open(folder / "frame/pairs.csv.gz", "rt", encoding="utf-8", newline="") as file:
        for r in csv.DictReader(file):
            key = int(r["t"]), r["group"], int(r["k"])
            i, j = int(r["i"]), int(r["j"])
            if key not in pairs or not 0 <= i < j < 16 or (i, j) in pairs[key]:
                raise ValueError("STOP pair key")
            probs = {m: int(r[m]) for m in ("SYNC", *OTHERS)}
            a, b = slots[key][i][2], slots[key][j][2]
            if (probs["IND"] != a*b or probs["SORT"] != 60*min(a, b)
                    or any(v % 60 or not 60*max(0, a+b-60) <= v <= 60*min(a, b)
                           for m, v in probs.items() if m != "IND")):
                raise ValueError("STOP probability")
            pairs[key][i, j] = probs
    if any(len(group) != len(PAIRS) for group in pairs.values()):
        raise ValueError("STOP incomplete pairs")

    outcomes, reasons = {}, Counter()
    with (folder / "shared/outcomes.csv").open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            t = int(row["t"])
            identity = t, row["key"]
            if identity not in needed or identity in outcomes:
                raise ValueError("STOP outcome key")
            outcomes[identity] = observation(row, signals[t+1] if t < 599 else "2021-12-31")
            if outcomes[identity] is None:
                reasons[row["source"] or row["state"]] += 1
    if outcomes.keys() != needed:
        raise ValueError("UNKNOWN outcome coverage")
    return signals, slots, pairs, outcomes, reasons


def verdict(lo, hi):
    if lo > hi:
        raise ValueError("STOP interval")
    if hi < 0:
        return "NEGATIVE"
    if lo > 0:
        return "POSITIVE"
    if lo == hi:
        return "ZERO"
    if hi == 0:
        return "NONPOSITIVE"
    if lo == 0:
        return "NONNEGATIVE"
    return "AMBIGUOUS"


def bits_for(t, group, outcomes):
    bits = []
    for i in range(16):
        key, threshold, _ = group[i]
        v = outcomes[t, key]
        bits.append(None if v is None else int(v <= threshold))
    return bits


def witness(p, q, observed, full, den):
    if len(full) != len(observed) or any(x not in (0, 1) or b not in (None, x)
                                        for x, b in zip(full, observed)):
        raise ArithmeticError("STOP incompatible witness")
    return sum((x-den*full[i]*full[j])**2 - (y-den*full[i]*full[j])**2
               for (i, j), x, y in zip(PAIRS, p, q, strict=True))


def evaluate(mod, p, q, bits, identity):
    lo, hi, arglo, arghi = mod.bounds(p, q, bits)
    if (witness(p, q, bits, arglo, mod.DEN), witness(p, q, bits, arghi, mod.DEN)) != (lo, hi):
        raise ArithmeticError("STOP unattained bound")
    relaxed = mod.relaxed(p, q, bits)
    known_pairs = relaxed.pop("known_pairs")
    known_delta = relaxed.pop("known_delta")
    if not (relaxed["free_lo"] <= relaxed["local_lo"] <= lo <= hi
            <= relaxed["local_hi"] <= relaxed["free_hi"]):
        raise ArithmeticError("STOP nesting")
    result = dict(**identity, known_pairs=known_pairs, known_delta=known_delta, lo=lo, hi=hi,
                  arglo="".join(map(str, arglo)), arghi="".join(map(str, arghi)))
    detail = dict(**identity, unknown_bits=bits.count(None),
                  observed="".join("?" if v is None else str(v) for v in bits),
                  status=verdict(lo, hi), affected=len(PAIRS)-known_pairs,
                  **relaxed, free_low_cost=lo-relaxed["free_lo"], free_high_cost=relaxed["free_hi"]-hi,
                  local_low_cost=lo-relaxed["local_lo"], local_high_cost=relaxed["local_hi"]-hi)
    return result, detail


def ratio(a, b):
    return Fraction(a, b) if b else None


def aggregate(rows, audit, scale):
    denominator = len(rows)*len(PAIRS)*scale
    lo = sum(r["lo"] for r in rows)
    hi = sum(r["hi"] for r in rows)
    known_count = sum(r["known_pairs"] for r in rows)
    known = sum(r["known_delta"] for r in rows)
    result = dict(dates=len(rows), pairs=len(rows)*len(PAIRS), known_pairs=known_count,
                  known_delta=known, known_mean=ratio(known, known_count*scale),
                  known_status=verdict(known, known) if known_count else "UNKNOWN",
                  lo=lo, hi=hi, denominator=denominator,
                  lower=Fraction(lo, denominator), upper=Fraction(hi, denominator),
                  status=verdict(lo, hi))
    counts = Counter(r["status"] for r in audit)
    for status in ("NEGATIVE", "POSITIVE", "ZERO", "NONPOSITIVE", "NONNEGATIVE", "AMBIGUOUS"):
        result[status.lower()] = counts[status]
    for mode in ("local", "free"):
        low = sum(r[mode+"_lo"] for r in audit)
        high = sum(r[mode+"_hi"] for r in audit)
        result[mode+"_lower"] = Fraction(low, denominator)
        result[mode+"_upper"] = Fraction(high, denominator)
        result[mode+"_excess_width"] = Fraction(high-low-(hi-lo), denominator)
        result[mode+"_status"] = verdict(low, high)
        result[mode+"_wider_dates"] = sum(bool(r[mode+"_low_cost"] or r[mode+"_high_cost"]) for r in audit)
    return result


def exclusions(group, rows, total, signals, scale):
    result = []
    denom = total["denominator"] - len(PAIRS)*scale
    for row in rows:
        t = row["t"]
        lo, hi = total["lo"]-row["lo"], total["hi"]-row["hi"]
        status = verdict(lo, hi)
        count = total["known_pairs"]-row["known_pairs"]
        known = total["known_delta"]-row["known_delta"]
        result.append(dict(group=group, omitted=t, signal=signals[t], kept=len(rows)-1,
                           lo=lo, hi=hi, denominator=denom, lower=Fraction(lo, denom),
                           upper=Fraction(hi, denom), status=status, changed=int(status != total["status"]),
                           known_pairs=count, known_mean=ratio(known, count*scale),
                           known_status=verdict(known, known) if count else "UNKNOWN"))
    return result


def stability(group, removed):
    result = []
    for field in ("lower", "upper"):
        for direction, selector in (("MIN", min), ("MAX", max)):
            extreme = selector(r[field] for r in removed)
            for record in removed:
                if record[field] == extreme:
                    result.append(dict(group=group, edge=field, direction=direction, **{
                        k: record[k] for k in ("omitted", "signal", "lower", "upper", "status")}))
    return result


def examples(mod, slots, pairs, outcomes):
    # Общий пример штаба и два конфликтующих назначения одному пропуску
    key = 425, "FIRST", 6
    frame = slots[key]
    p = pairs[key][0, 1]
    obs = bits_for(425, frame, outcomes)
    event = obs[0]*obs[1]
    single = dict(t=425, group="FIRST", k=6, i=0, j=1, threshold_i=frame[0][1],
                  threshold_j=frame[1][1], value_i=outcomes[425, frame[0][0]],
                  value_j=outcomes[425, frame[1][0]], bit_i=obs[0], bit_j=obs[1], event=event,
                  sync=p["SYNC"], ind=p["IND"],
                  delta=(p["SYNC"]-mod.DEN*event)**2 - (p["IND"]-mod.DEN*event)**2)
    a, b = [3600, 0, 0], [0, 0, 3600]
    bits = [1, None, 1]
    lo, hi, arglo, arghi = mod.bounds(a, b, bits)
    synthetic = dict(bits=bits, reason="one deliberately unknown indicator shared by two pairs",
                     p=a, q=b, lo=lo, hi=hi, arglo=arglo, arghi=arghi,
                     **mod.relaxed(a, b, bits))
    return single, synthetic


def event_split(g, t, bits, forecasts, answer, den):
    """Вклад пар с событием и без него на одной и той же наблюдаемой части"""
    hits = count = event = other = 0
    for (i, j), p in forecasts.items():
        if bits[i] is None or bits[j] is None:
            continue
        count += 1
        if bits[i] * bits[j]:
            hits += 1
            event += (p["SYNC"]-den)**2 - (p["IND"]-den)**2
        else:
            other += p["SYNC"]**2 - p["IND"]**2
    if count != answer["known_pairs"] or event + other != answer["known_delta"]:
        raise ArithmeticError("STOP event split")
    return dict(group=g, t=t, known_pairs=count, joint=hits, rest=count-hits,
                joint_delta=event, rest_delta=other, known_delta=event+other,
                known_mean=ratio(event+other, count*den**2))


def calculate(root):
    verify(root)
    mod = load("brier")
    signals, slots, pairs, outcomes, reasons = inputs(root / REVIEW)
    answers, diagnostics, coverage, events = [], [], [], []
    missing_dates = set()
    for (t, g, k), thresholds in slots.items():
        bits = bits_for(t, thresholds, outcomes)
        if bits.count(None):
            missing_dates.add(t)
        if k == 6:
            m = bits.count(None)
            known = (16-m)*(15-m)//2
            coverage.append(dict(t=t, signal=signals[t], group=g, known=16-m, missing=m,
                                 known_pairs=known, affected_pairs=len(PAIRS)-known))
        forecasts = pairs[t, g, k]
        p = [forecasts[ij]["SYNC"] for ij in PAIRS]
        for other in OTHERS:
            q = [forecasts[ij][other] for ij in PAIRS]
            answer, detail = evaluate(mod, p, q, bits, dict(t=t, group=g, k=k, other=other))
            if k == 6 and other == "IND":
                events.append(event_split(g, t, bits, forecasts, answer, mod.DEN))
            answers.append(answer)
            diagnostics.append(dict(**detail, signal=signals[t]))

    comparisons, removed, extremes = [], [], []
    for g in GROUPS:
        for k in K:
            for other in OTHERS:
                def match(row):
                    return (row["group"], row["k"], row["other"]) == (g, k, other)
                rows = [r for r in answers if match(r)]
                details = [r for r in diagnostics if match(r)]
                total = aggregate(rows, details, mod.SCALE)
                comparisons.append(dict(group=g, k=k, other=other, **total))
                if k == 6 and other == "IND":
                    minus = exclusions(g, rows, total, signals, mod.SCALE)
                    removed.extend(minus)
                    extremes.extend(stability(g, minus))

    single, synthetic = examples(mod, slots, pairs, outcomes)
    sizes = {}
    for g in GROUPS:
        sub = [v for v in coverage if v["group"] == g]
        changes = [r for r in removed if r["group"] == g]
        split = {name: sum(row[name] for row in events if row["group"] == g)
                 for name in ("joint", "rest", "joint_delta", "rest_delta")}
        sizes[g] = dict(**split, known=sum(v["known"] for v in sub), unknown=sum(v["missing"] for v in sub),
                        complete_dates=sum(v["missing"] == 0 for v in sub),
                        incomplete_dates=sum(v["missing"] > 0 for v in sub),
                        complete_pairs=sum(v["known_pairs"] for v in sub),
                        affected_pairs=sum(v["affected_pairs"] for v in sub),
                        deletion_statuses=dict(Counter(v["status"] for v in changes)),
                        changed_dates=[v["omitted"] for v in changes if v["changed"]])
    summary = dict(role="astra", revision=REVISION, manifest_sha256=DIGEST, runtime="CPython 3.13",
                   inputs=["frame/thresholds.csv.gz", "frame/pairs.csv.gz", "shared/outcomes.csv"],
                   source="S03 development price changes", probability_denominator=mod.DEN,
                   loss_denominator=mod.SCALE, units="Brier score difference, SYNC minus other",
                   known=len(outcomes)-sum(reasons.values()), unknown=sum(reasons.values()),
                   reasons=dict(reasons), unique_keys=len(outcomes), dates=len(signals),
                   incomplete_dates=len(missing_dates), by_group=sizes, comparisons=comparisons,
                   extremes=extremes, example=single, synthetic=synthetic,
                   portfolio_run="STOP", training="STOP", market_execution="UNKNOWN",
                   independent_validation="UNKNOWN", verified_broad_market_years=0)
    return dict(bounds=answers, relaxation=diagnostics, coverage=coverage,
                comparisons=comparisons, exclusions=removed, extremes=extremes, events=events, example=[single]), summary


def encode(x):
    return float(x) if isinstance(x, Fraction) else x


def main(root, out):
    tables, summary = calculate(root)
    chapter = load("chapter").render(tables, summary)
    out.mkdir(exist_ok=True, parents=True)
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({k: encode(x) for k, x in row.items()} for row in rows)
    payload = json.dumps(summary, default=encode, allow_nan=False, sort_keys=True,
                         ensure_ascii=False, indent=2)
    (out / "summary.json").write_text(payload + "\n", encoding="utf-8", newline="\n")
    (out / "section.md").write_text(chapter.rstrip() + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
