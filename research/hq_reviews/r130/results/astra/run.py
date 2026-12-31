"""Входы B по 60 закрытым парам на фиксированных 300 датах R130"""

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r130 import feed
from r130.results.astra import api, metrics


def date_counts(signal, end):
    rows = signal["members"]
    names, no_key, no_fields = api.screen(rows, "values")
    current = set(names)
    full = {k for k, r in rows.items() if feed.eligible(r, 11)}
    candidates = set(feed.candidates(signal))
    v16 = set(feed.select(signal, "V16"))
    return dict(signal=signal["day"], end=end, members=len(rows), no_key=no_key,
                no_fields=no_fields, b=len(current), full=len(full), common=len(current & full),
                b_only=len(current - full), full_only=len(full - current),
                candidates=len(candidates), b_extra=len(current - candidates),
                v16=len(v16), outside_b=len(v16 - current)), tuple(sorted(current))


def past_counts(pair):
    rows = pair["rows"]
    keys, no_key, no_fields = api.screen(rows, "features")
    out = dict(start=pair["start"], day=pair["day"], members=len(rows),
               early_source="s03" if pair["day"] < "1995-02-01" else "snapshot",
               no_key=no_key, no_fields=no_fields, qualified=len(keys))
    for sample in feed.SAMPLES:
        raw = api.observed(pair, rows, sample)
        used = api.observed(pair, keys, sample)
        with_key = api.observed(pair, (k for k, r in rows.items()
                                      if r["permno"] is not None or r["cusip"] is not None), sample)
        out[sample + "_raw"] = raw
        out[sample + "_raw_no_key"] = raw - with_key
        out[sample + "_raw_no_fields"] = with_key - used
        out[sample + "_missing"] = len(keys) - used
        out[sample] = used
    return out


def describe(signal, history, end, sample, current, previous):
    answer = api.support(signal, history, sample)
    counts, good = answer["counts"], answer["good"]
    if answer["current"] != current or counts != tuple(p[sample] for p in previous):
        raise ValueError("Различие между функцией и составом календарного окна")
    lost = {k: sum(p[k] for p in previous) for k in ("members", "no_key", "no_fields")}
    missed = sum(p[sample + "_missing"] for p in previous)
    if sum(counts) + missed + lost["no_key"] + lost["no_fields"] != lost["members"]:
        raise ValueError("Нарушена сумма причин")
    day = signal["day"]
    window = dict(signal=day, end=end, sample=sample, first_start=previous[0]["start"],
                  last_end=previous[-1]["day"], **lost, no_answer=missed,
                  usable=sum(counts), empty=counts.count(0), thin=sum(0 < n < 60 for n in counts),
                  key_months=sum(p["members"] - p["no_key"] >= api.MIN_ROWS for p in previous),
                  field_months=sum(p["qualified"] >= api.MIN_ROWS for p in previous),
                  good=good, ready=int(answer["ready"]), strict=int(good == 60),
                  early_pairs=sum(p["early_source"] == "s03" for p in previous))
    return window, metrics.mass_row(day, end, sample, counts, previous)


def check_past(past):
    # Контроль готовой сводки только после расчета
    with (Path(feed.__file__).parent / "shared/past.csv").open(encoding="utf-8") as file:
        for ref in csv.DictReader(file):
            p = past.get(ref["day"])
            if p is None:
                continue
            early = int(ref["early_s03"]) if p["early_source"] == "s03" else int(ref["known"])
            if (ref["start"] != p["start"] or int(ref["members"]) != p["members"]
                    or int(ref["known"]) != p["BASE_raw"] or early != p["EARLY_raw"]
                    or int(ref["any_known"]) != p["ANY_raw"]):
                raise ValueError(f"{ref['day']} - расхождение счетчиков исходных пар")


def inputs(root):
    # При повреждении блока продолжаем получение независимых дат
    stream = iter(feed.windows(root))
    for i, day in enumerate(feed.DAYS):
        if stream is None:
            stream = iter(feed.windows(root, first=day))
        try:
            signal, history = next(stream)
        except (ValueError, StopIteration, KeyError, OSError):
            yield day, None, None
            stream = None
            continue
        if signal["day"] != day:
            raise ValueError(f"{day} - сдвиг сигнала")
        yield day, signal, history


def collect(root):
    past, windows, current, mass, stops = {}, {}, {}, {}, []
    ends = feed.CALENDAR[1:]
    for end, (day, signal, history) in zip(ends, inputs(root), strict=True):
        if signal is None or history is None:
            stops.append(dict(signal=day, end=end, reason="INPUT_UNAVAILABLE"))
            continue
        try:
            api.calendar(signal, history)
            now, names = date_counts(signal, end)
            previous = []
            for pair in history:
                key = pair["day"]
                if key not in past:
                    past[key] = past_counts(pair)
                previous.append(past[key])
            group = {v: describe(signal, history, end, v, names, previous) for v in feed.SAMPLES}
        except ValueError as exc:
            stops.append(dict(signal=day, end=end, reason=str(exc)))
            continue
        current[end] = now
        for sample, (row, info) in group.items():
            windows[end, sample] = row
            mass[end, sample] = info
    check_past(past)
    return dict(past=list(past.values()), current=list(current.values()),
                windows=list(windows.values()), concentration=list(mass.values()),
                coverage=metrics.periods(ends, windows, current, feed.SAMPLES), stops=stops)


def main(root, out, data):
    if Path(__file__).resolve().parents[5] != root.resolve():
        raise ValueError("Требуется корень текущей копии")
    from r130.results.astra.report import report
    tables = collect(data)
    summary, section = report(tables)
    tables["concentration"] = [metrics.display(r) for r in tables["concentration"]]
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if not rows:
            continue
        with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                      encoding="utf-8")
    (out / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
