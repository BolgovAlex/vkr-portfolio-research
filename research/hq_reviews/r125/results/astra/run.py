"""Один проход по готовым парам, только агрегаты и публичные примеры S03"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict, deque
from importlib.util import module_from_spec, spec_from_file_location
from math import fsum
from pathlib import Path


BASE = "08b65564c930d092ecaf4208ed66d5c1c1986124"
FOLDER = "research/hq_reviews/r125"
MANIFEST = "5387df9019079f0ffeb68c9c0bbfb7b4a73bd4258a5e9e42362900e1722d8f8c"
U = "UNKNOWN"
REASONS = ("START_NO_CLOSE", "END_OUTSIDE", "END_NO_CLOSE", "CROSSING",
           "NO_ENDPOINT", "NOT_21_SESSIONS", "OK")
COUNTS = ("members", "feature", "raw_endpoint", "ignore_length", "calendar_error",
          "exact", "joint", "snapshot", "intersection", "only_s03", "only_snapshot", "neither")


def load(path):
    spec = spec_from_file_location("r125_" + path.stem, path)
    if not spec or not spec.loader:
        raise ImportError(path.name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = load(Path(__file__).with_name("api.py"))


def reader(root):
    folder = root / FOLDER
    manifest = (folder / "astra.sha256").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != MANIFEST:
        raise ValueError("astra.sha256")
    for line in manifest.decode().splitlines():
        digest, name = line.split()
        if name.endswith((".py", ".csv", "local.sha256")):
            if hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
                raise ValueError(f"manifest: {name}")
    return load(folder / "pairs.py")


def start_inputs(day, base):
    """Фиксировать все метки и значения s до чтения строки с исходом"""
    start = {}
    for r in base:
        ticker = r["ticker"]
        if r["day"] != day or ticker in start:
            raise ValueError("base: конфликт даты или метки")
        start[ticker] = (r["observed"], r["values"]["momentum_21"])
    return start


def month(start, end, inputs, rows, example=False):
    """Не передавать сведения новой версии в таблицы отдельных меток"""
    seen = set()
    codes = {}
    reasons = Counter()
    snapshot = raw = features = 0
    differences = []
    example_row = None
    if not rows:
        raise ValueError("rows: нет состава начала")
    sessions = rows[0]["sessions"]
    for row in rows:
        symbol = row["ticker"]
        if (row["start"], row["end"], row["sessions"]) != (start, end, sessions):
            raise ValueError("rows: конфликт дат или счетчика сессий")
        if symbol in seen or symbol not in inputs:
            raise ValueError("rows: повтор или чужая метка")
        seen.add(symbol)
        observed, feature = inputs[symbol]
        if observed is not row["start_seen"]:
            raise ValueError("rows: статус начала расходится с S03")
        answer = api.exact(row)
        y = answer["value"]
        reasons[answer["reason"]] += 1
        raw += row["endpoint"] is not None
        features += feature is not None
        codes[symbol] = ("N", "Y", "F", "B")[2 * (feature is not None) + (y is not None)]

        # Только общее пересечение для сопоставления версий после отдельного расчета
        factor = row["factor"]
        if factor is not None:
            snapshot += 1
            if y is not None:
                differences.append(y - (factor - 1.0))
        if example and symbol == "AAPL":
            example_row = dict(start=start, end=end, ticker=symbol, sessions=sessions,
                               s03_start_momentum_21=feature, s03_end_momentum_21=row["endpoint"],
                               s03_change=y, reason=answer["reason"])
    if seen != inputs.keys():
        raise ValueError("rows: пропущены метки начала")
    exact = reasons["OK"]
    wrong = reasons["NOT_21_SESSIONS"]
    overlap = len(differences)
    counts = dict(start=start, end=end, sessions=sessions, members=len(seen), feature=features,
                  raw_endpoint=raw, ignore_length=exact + wrong, calendar_error=wrong,
                  exact=exact, joint=sum(c == "B" for c in codes.values()),
                  snapshot=snapshot, intersection=overlap, only_s03=exact - overlap,
                  only_snapshot=snapshot - overlap, neither=len(seen) - exact - snapshot + overlap)
    counts.update({k.lower(): reasons[k] for k in REASONS[:-2]})
    if sum(reasons[k] for k in REASONS) != len(seen):
        raise ValueError("unclassified row")
    # Только внутренний итог по срезу. В выходах разности публикуются по всему пересечению
    comparison = (fsum(differences), fsum(map(abs, differences)), sum(d != 0 for d in differences))
    return counts, codes, example_row, comparison


def combine(rows):
    return dict(intervals=len(rows), months_exact=sum(r["exact"] > 0 for r in rows),
                snapshot_empty=sum(r["snapshot"] == 0 for r in rows),
                empty_with_s03=sum(r["snapshot"] == 0 and r["exact"] > 0 for r in rows),
                exact_in_empty=sum(r["exact"] for r in rows if r["snapshot"] == 0),
                **{k: sum(r[k] for r in rows) for k in COUNTS})


def window(asof, rows, starts, last_end):
    if (len(rows) != 60 or [r["start"] for r in rows] != starts or rows[-1]["end"] != last_end
            or any(r["end"] >= asof for r in rows)
            or [r["end"] for r in rows][:-1] != starts[1:]):
        raise ValueError("window: нарушены границы истории")
    return dict(asof=asof, first=rows[0]["start"], last=rows[-1]["start"],
                last_end=rows[-1]["end"], **combine(rows))


def presence(masks):
    """Только статусы признака и исхода S03 по всем исходным составам первого окна"""
    table = []
    for ticker in sorted(set().union(*masks)):
        codes = "".join(m.get(ticker, "X") for m in masks)
        table.append(dict(ticker=ticker, present=len(masks) - codes.count("X"),
                          feature=codes.count("B") + codes.count("F"),
                          exact=codes.count("B") + codes.count("Y"),
                          joint=codes.count("B"), s03_status=codes))
    return table


def calculate(pairs, root):
    starts = pairs.span(pairs.LAST)
    signals = pairs.signals()
    if len(starts) != 359 or len(signals) != 300:
        raise ValueError("calendar: неверная длина")
    monthly, windows, examples, masks, comparisons = [], [], [], [], []
    recent = deque(maxlen=60)
    public = pairs.tape.months(starts)
    intervals = pairs.blocks(pairs.LAST, root)
    for i, expected in enumerate(starts):
        day, base, _ = next(public)
        if day != expected:
            raise ValueError("calendar: дата среза")
        inputs = start_inputs(day, base)
        start, end, rows, _ = next(intervals)
        asof = signals[max(i - 59, 0)]
        if start != day or not start < end < asof:
            raise ValueError("calendar: выход за префикс решения")
        counts, codes, example, comparison = month(start, end, inputs, rows, i < 3)
        monthly.append(counts)
        comparisons.append(comparison)
        if i < 60:
            masks.append(codes)
        if example is not None:
            examples.append(example)
        recent.append(counts)
        if len(recent) == 60:
            windows.append(window(asof, recent, pairs.span(asof)[-60:], pairs.tape.dates(asof)[-2]))
    if next(intervals, None) is not None or len(examples) != 3:
        raise ValueError("calendar: состав пар или примеры AAPL")
    groups = defaultdict(list)
    for row in monthly:
        groups[row["sessions"]].append(row)
    by_length = [dict(sessions=n, **combine(g)) for n, g in sorted(groups.items())]
    totals = combine(monthly)
    common = totals["intersection"]
    signed, absolute, different = zip(*comparisons)
    comparison = dict(n=common, unequal_binary64=sum(different),
                      mean_s03_minus_snapshot=fsum(signed) / common if common else U,
                      mean_absolute_difference=fsum(absolute) / common if common else U)
    history = presence(masks)
    if any(sum(r[k] for r in history) != windows[0][k] for k in ("feature", "exact", "joint")):
        raise ValueError("first window: несовпадение по меткам")
    tables = dict(months=monthly, sessions=by_length, windows=windows,
                  first_window=history, aapl=examples)
    report = dict(base=BASE, manifest_sha256=MANIFEST, role="astra", population="US_S03_INDEX",
                  status="RETROSPECTIVE_ONLY", unit="fraction", total=totals, intersection=comparison,
                  first_window=windows[0], last_window=windows[-1], signal_count=len(windows),
                  first_window_labels=len(history), first_window_any_joint=sum(r["joint"] > 0 for r in history),
                  availability_at_signal=U, series_equivalence=U, archived_security_continuity=U,
                  holder_return=U, portfolio_years_run=0, training="STOP", trading="STOP")
    return tables, report


def save(output, tables, report):
    section = load(Path(__file__).with_name("chapter.py")).render(tables, report)
    output.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (output / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: U if v is None else v for k, v in row.items()})
    (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section, encoding="utf-8")


def main(root, output, local):
    if output.resolve().is_relative_to(local.resolve()):
        raise ValueError("Каталог ленты закрыт для записи")
    tables, report = calculate(reader(root), local)
    save(output, tables, report)


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
    except OSError:
        raise SystemExit("Проверьте доступность входов и укажите новый каталог результата") from None
