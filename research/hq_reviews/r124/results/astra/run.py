"""Ранги архивных срезов и эффект двух изолированных раскрытий R124"""

import csv
import hashlib
import json
import sys
from fractions import Fraction as F
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


BASE = "114dcdf53a891c2d0795091e985fd3c07a99e99f"
FOLDER = "research/hq_reviews/r124"
MANIFEST = "1b4de822ff3c43002bfb810d081b46fd6fd525104726ead3034ad993d2ac3395"
EARLY = "1991-11-29"
FIRST = "1996-12-31"
LAST = "2021-11-30"
CASES = {EARLY: ("AAPL", "relative_volume_20"), FIRST: ("AAMRQ-201312", "parkinson_21_annualized")}
U = "UNKNOWN"


def load(path):
    spec = spec_from_file_location("astra_" + path.stem, path)
    if not spec or not spec.loader:
        raise ImportError(path.name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def program(root):
    folder = root / FOLDER
    manifest = (folder / "astra.sha256").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != MANIFEST:
        raise ValueError("astra.sha256")
    hashes = {path: h for h, path in (line.split() for line in manifest.decode().splitlines())}
    # Контрольная сумма каждого запрошенного блока отдельно проверяется в tape
    for name in ("tape.py", "shared/dates.csv", "shared/market.csv"):
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != hashes[f"{FOLDER}/{name}"]:
            raise ValueError(name)
    return load(folder / "results/astra/api.py")


def month_number(day):
    return int(day[:4]) * 12 + int(day[5:7]) - 1


def windows(tape):
    for phase, first, last in (("HISTORY", EARLY, "1996-10-31"), ("SIGNAL", FIRST, LAST)):
        days = [d for d in tape.dates(last) if first <= d <= last]
        if (list(map(month_number, days)) != list(range(month_number(first), month_number(last) + 1))
                or days[0] != first or days[-1] != last):
            raise ValueError(f"calendar: {phase}")
        yield phase, days


def digest(ranked):
    h = hashlib.sha256()
    for ticker, row in ranked.items():
        fields = [U if r is None else str(r) for r in row.values()]
        line = json.dumps([ticker, *fields], ensure_ascii=False, separators=(",", ":"))
        h.update((line + "\n").encode())
    return h.hexdigest()


def describe(phase, day, base, ranked, fields, totals):
    """Ранги внутри месяца, между месяцами только суммы счетчиков"""
    result: dict = dict(phase=phase, day=day, members=len(base), known=0, missing=0,
                  neutral=0, raw_zero=0, zero_both=0, empty_columns=0)
    if len(ranked) != len(base):
        raise ValueError(f"roster: {day}")
    for field in fields:
        known = neutral = raw_zero = both = 0
        column = []
        for row in base:
            value = row["values"][field]
            rank = ranked[row["ticker"]][field]
            if (value is None) != (rank is None):
                raise ValueError(f"mask: {day} {field}")
            if rank is not None:
                column.append(rank)
                known += 1
                neutral += rank == 0
                raw_zero += value == 0
                both += rank == 0 and value == 0
        if sum(column, F()) != 0:
            raise ValueError(f"centering: {day} {field}")
        stats = totals.setdefault((phase, field), dict(phase=phase, field=field, dates=0,
                                  known=0, missing=0, neutral=0, raw_zero=0, zero_both=0,
                                  empty_columns=0, min_known=known, max_known=known))
        stats["dates"] += 1
        stats["min_known"] = min(stats["min_known"], known)
        stats["max_known"] = max(stats["max_known"], known)
        for k, count in (("known", known), ("missing", len(base) - known), ("neutral", neutral),
                         ("raw_zero", raw_zero), ("zero_both", both), ("empty_columns", int(not known))):
            result[k] += count
            stats[k] += count
    result["rank_sha256"] = digest(ranked)
    return result


def single_copy(day, base, extra):
    """Меняется одна ячейка, остальные дополнения не переносятся"""
    ticker, field = CASES[day]
    sources = [r for r in extra if r["day"] == day and r["ticker"] == ticker]
    early = [r for r in sources if r["source"] == "early"]
    if len(early) != 1 or len({r["id"] for r in sources}) != 1:
        raise ValueError(f"early: {day} {ticker}")
    value = early[0]["values"][field]
    matches = [i for i, row in enumerate(base) if row["day"] == day and row["ticker"] == ticker]
    if len(matches) != 1 or value is None:
        raise ValueError(f"missing target: {day} {ticker}")
    i = matches[0]
    if base[i]["values"][field] is not None:
        raise ValueError(f"observed target: {day} {ticker}")
    copy = list(base)
    copy[i] = dict(base[i], values={**base[i]["values"], field: value})
    return copy, value


def place(centered, n):
    return None if centered is None else n * (centered + F(1, 2)) + F(1, 2)


def disclosure(api, day, base, extra, before):
    ticker, field = CASES[day]
    modified, x = single_copy(day, base, extra)
    after = api.ranks(modified)
    values = {row["ticker"]: row["values"][field] for row in base if row["values"][field] is not None}
    n = len(values)
    lower = sum(y < x for y in values.values())
    higher = sum(y > x for y in values.values())
    expected = F(lower - higher, 2 * (n + 1))
    if after[ticker][field] != expected or before.keys() != after.keys():
        raise ValueError(f"target rank: {day}")
    changes, deltas = [], {}
    for symbol in before:
        if any(before[symbol][f] != after[symbol][f] for f in api.FIELDS if f != field):
            raise ValueError(f"outside column: {day} {symbol}")
        a, b = before[symbol][field], after[symbol][field]
        if symbol in values:
            y = values[symbol]
            sign = (y > x) - (y < x)
            diff = b - a
            if diff != (F(sign, 2) - a) / (n + 1):
                raise ValueError(f"shift: {day} {symbol}")
            deltas[symbol] = diff
        elif symbol != ticker and b is not None:
            raise ValueError(f"unrelated missing cell: {symbol}")
        if a != b:
            changes.append(dict(day=day, field=field, ticker=symbol,
                                place_before=place(a, n), place_after=place(b, n + 1),
                                rank_before=a, rank_after=b, shift=deltas.get(symbol),
                                change="REVEALED" if symbol == ticker else "RERANKED"))
    largest = max(map(abs, deltas.values()), default=None)
    winners = sorted(s for s, d in deltas.items() if abs(d) == largest)
    info = dict(day=day, ticker=ticker, field=field, source="early",
                value_after=repr(x), known_before=n, known_after=n + 1,
                unknown_before=len(base) - n, unknown_after=len(base) - n - 1,
                lower=lower, tied=n - lower - higher, higher=higher,
                place_after=place(expected, n + 1), rank_after=expected,
                down=sum(d < 0 for d in deltas.values()), up=sum(d > 0 for d in deltas.values()),
                unchanged_known=sum(d == 0 for d in deltas.values()),
                max_abs_shift=largest, max_tickers="|".join(winners) or U,
                net_shift=sum(deltas.values(), F()), total_abs_shift=sum(map(abs, deltas.values()), F()),
                missing_target_after="|".join(f for f in api.FIELDS if after[ticker][f] is None))
    return info, changes


def examples(base, before):
    """Короткие примеры сырых значений и равных мест первого сигнала"""
    results = []
    for field, labels in (("parkinson_21_annualized", ("JNJ", "MDR", "T")), ("momentum_21", ("ADM",))):
        observed = {r["ticker"]: r["values"][field] for r in base if r["values"][field] is not None}
        for ticker in labels:
            value = observed[ticker]
            counts = dict(lower=sum(x < value for x in observed.values()),
                          equal=sum(x == value for x in observed.values()),
                          higher=sum(x > value for x in observed.values()))
            results.append(dict(day=FIRST, ticker=ticker, field=field, value=repr(value),
                                **counts, rank=before[ticker][field]))
    return sorted(results, key=lambda row: row["ticker"])


def calculate(api):
    totals, slices, effects, changes, initial = {}, [], [], [], []
    for phase, days in windows(api.tape):
        for day, base, extra in api.tape.months(days):
            before = api.ranks(base)
            slices.append(describe(phase, day, base, before, api.FIELDS, totals))
            if day in CASES:
                info, rows = disclosure(api, day, base, extra, before)
                effects.append(info)
                changes.extend(rows)
            if day == FIRST:
                initial = examples(base, before)
    return dict(slices=slices, fields=list(totals.values()), disclosures=effects,
                changes=changes, examples=initial)


def encode(row):
    return {k: U if v is None else str(v) if isinstance(v, F) else v for k, v in row.items()}


def summary(data):
    spans = {}
    for phase in ("HISTORY", "SIGNAL"):
        rows = [r for r in data["slices"] if r["phase"] == phase]
        counts = {key: sum(r[key] for r in rows) for key in
                  ("members", "known", "missing", "neutral", "raw_zero", "zero_both", "empty_columns")}
        spans[phase] = dict(start=rows[0]["day"], end=rows[-1]["day"], dates=len(rows), **counts,
                            zero_if_missing_replaced=counts["missing"] + counts["neutral"])
    return dict(base=BASE, manifest_sha256=MANIFEST, role="astra", population="US_S03_INDEX",
                status="RETROSPECTIVE_ONLY", base_slices=spans,
                disclosures=[encode(r) for r in data["disclosures"]],
                changed_rows=len(data["changes"]), historical_version_available=U,
                broad_market_coverage=U, prediction="STOP", historical_trading="STOP")


def main(root, output):
    data = calculate(program(root))
    report = summary(data)
    section = load(Path(__file__).with_name("chapter.py")).render(data, report)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in data.items():
        with (output / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(map(encode, rows))
    (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
