"""Статическая проверка единицы акции по описи Astra R116"""

import csv
import gzip
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import groupby
from pathlib import Path


def _module(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


advance = _module("api").advance
ROOT = Path("research/hq_reviews/r116")
SOURCE = "3da4708a987c42089328151168c909224444af7a"
UNKNOWN = "UNKNOWN"


def read(path):
    reader = gzip.open if path.suffix == ".gz" else open
    with reader(path, "rt", encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def key(r):
    return r["date"], int(r["issue"])


def sessions(paths, events, overlay):
    actions = defaultdict(list)
    for event in events:
        actions[key(event)].append(event)
    prices = {}
    for mark in overlay:
        if key(mark) in prices:
            raise ValueError("Повтор решения о цене")
        prices[key(mark)] = mark
    previous = None
    rank = 0
    for k, group in groupby(paths, key):
        if previous is not None and k <= previous:
            raise ValueError("Нарушена сортировка по сессии и выпуску")
        if previous is None or k[0] != previous[0]:
            rank += 1
        previous = k
        rows = list(group)
        overlay_row = prices.pop(k, None)
        if overlay_row is None:
            if len({r["old"] for r in rows}) != 1:
                raise ValueError("Отсутствует решение по расхождению цен")
            main = cta = rows[0]["old"]
            reason = "PATH"
        else:
            main, cta, reason = (overlay_row[t] for t in ("main", "cta_first", "reason"))
        if (main and Fraction(main) <= 0) or (cta and Fraction(cta) <= 0):
            raise ValueError("Ожидается положительная цена или пустое поле")
        yield rank, k, rows, actions.pop(k, []), main, cta, reason
    if actions or prices:
        raise ValueError("Событие или решение о цене без сессии")


def multiply(before, split):
    return None if before is None or split is None else before * split


def origin(issue, signal, day, index):
    return dict(issue=issue, signal=signal, first=day, index=index,
                local_factor=1, rows=0, marked=0, unknown=0, marked_unknown=0)


class Segment:
    """Максимальный участок без пропуска в календаре всей панели"""

    def __init__(self, issue, first, rank, first_span):
        self.issue = issue
        self.first = first
        self.first_rank = rank
        self.first_span = first_span
        self.factor = 1
        self.days = []
        self.origins = {}
        self.counts = Counter()
        self.last_row = {}

    def add(self, rows, events, main):
        day = rows[0]["date"]
        result = advance(rows, events, self.factor)
        split = result["split"]
        self.factor = result["factor_after"]
        self.days.append((day, split, bool(main)))
        self.counts["marked"] += bool(main)
        self.counts["unknown"] += self.factor is None
        self.counts["marked_unknown"] += bool(main) and self.factor is None
        self.counts["shared"] += len(rows) == 2

        # Второй масштаб обособлен от непрерывного держателя
        for row in rows:
            signal = row["signal"]
            if signal not in self.origins:
                self.origins[signal] = origin(self.issue, signal, day, len(self.days) - 1)
            item = self.origins[signal]
            local = multiply(item["local_factor"], split)
            item["local_factor"] = local
            item["rows"] += 1
            item["marked"] += bool(main)
            item["unknown"] += local is None
            item["marked_unknown"] += bool(main) and local is None
            item["last"] = day
            item["last_quote"] = row["quote"]
            if row["old"] and "first_old" not in item:
                item["first_old"] = day
                item["first_old_price"] = row["old"]
                item["first_main"] = main
            if local is not None and row["factor"]:
                self.counts["checked"] += 1
                self.counts["differences"] += Fraction(row["factor"]) != local
        self.last_row = rows[-1]
        return result

    def summarize(self, boundaries):
        # Только ретроспективная группировка уже зафиксированных дневных действий
        # Для одного старта до сессии учитывается и само действие этого дня
        starts = defaultdict(list)
        for item in self.origins.values():
            starts[item["index"]].append(item)
        suffix = 1
        priced = unknown = priced_unknown = 0
        first_unknown = None
        n = len(self.days)
        for i in range(n - 1, -1, -1):
            day, split, has_price = self.days[i]
            close_scale = suffix
            close_unknown, close_priced_unknown = unknown, priced_unknown
            priced += has_price
            suffix = multiply(split, suffix)
            if split is None:
                first_unknown = day
                unknown = n - i
                priced_unknown = priced
            for item in starts.get(i, ()):
                item.update(segment=self.first, through=self.days[-1][0],
                            horizon=n - i, priced=priced, first_unknown=first_unknown,
                            days_unknown=unknown, priced_unknown=priced_unknown,
                            final_factor=suffix, from_close_factor=close_scale,
                            close_unknown=close_unknown, close_priced_unknown=close_priced_unknown)
                boundaries.append(item)
        if suffix != self.factor:
            raise AssertionError("Не совпали два порядка умножения")
        return dict(issue=self.issue, first=self.first, last=self.days[-1][0],
                    sessions=n, signals=len(self.origins), shared=self.counts["shared"],
                    marked=self.counts["marked"], unknown=self.counts["unknown"],
                    marked_unknown=self.counts["marked_unknown"], first_unknown=first_unknown,
                    factor_after=self.factor, checked=self.counts["checked"],
                    differences=self.counts["differences"])


def action_record(seg, rows, events, before, result, main):
    e = [r for r in events if r["kind"] == "splits"]
    split = result["split"]
    # Обе ошибки измеряются относительно однократного применения к одной акции
    naive = None if split is None else split ** (len(e) - 1)
    return dict(issue=seg.issue, date=rows[0]["date"], segment=seg.first,
                signals="|".join(r["signal"] for r in rows), records=len(e),
                source="|".join(sorted({r["status"] for r in e})) or "BASIS_FAILURE",
                main=main, factor_before=before, split=split,
                factor_after=result["factor_after"], status=result["status"],
                twice_over_once=split, by_records_over_once=naive)


def scan(paths, events, overlay):
    active = {}
    spans, actions, gaps, boundaries, restored = [], [], [], [], []
    dates_unknown, issues_unknown = set(), set()
    counts = Counter()
    seen = set()
    for rank, (day, issue), rows, changes, main, cta, reason in sessions(paths, events, overlay):
        rows.sort(key=lambda r: r["signal"])
        seg = active.get(issue)
        if seg and seg.first_rank + len(seg.days) != rank:
            spans.append(seg.summarize(boundaries))
            last = seg.last_row
            gaps.append(dict(issue=issue, previous_signal=last["signal"], previous=last["date"],
                             previous_quote=last["quote"], previous_factor=seg.factor,
                             missed=rank - seg.first_rank - len(seg.days),
                             next_signal=rows[0]["signal"], resumed=day,
                             old=rows[0]["old"], main=main, carried_factor=None))
            seg = None
        if seg is None:
            seg = active[issue] = Segment(issue, day, rank, issue not in active)
        for row in rows:
            path = issue, row["signal"]
            if row["signal"] not in seg.origins:
                if path in seen:
                    raise ValueError("Исходный путь пересекает пропуск сессий")
                seen.add(path)
        before = seg.factor
        result = seg.add(rows, changes, main)
        if result["split"] is None or any(e["kind"] == "splits" for e in changes):
            actions.append(action_record(seg, rows, changes, before, result, main))
        if main and seg.factor is None:
            dates_unknown.add(day)
            issues_unknown.add(issue)
        counts["keys"] += 1
        counts["rows"] += len(rows)
        counts["sessions"] = rank
        counts["events"] += len(changes)
        counts["cta_priced"] += bool(cta)
        counts["cta_priced_unknown"] += bool(cta) and seg.factor is None
        counts["issue_first_priced_unknown"] += bool(main) and (
            not seg.first_span or seg.factor is None)
        for row in rows:
            if main and not row["old"]:
                local = seg.origins[row["signal"]]["local_factor"]
                restored.append(dict(issue=issue, date=day, signal=row["signal"],
                                     quote=row["quote"], main=main, reason=reason,
                                     segment=seg.first, split=result["split"],
                                     segment_factor=seg.factor, path_factor=local,
                                     status=result["status"]))
    for seg in active.values():
        spans.append(seg.summarize(boundaries))
    spans.sort(key=lambda r: (r["issue"], r["first"]))
    boundaries.sort(key=lambda r: (r["issue"], r["signal"]))
    counts.update(issues=len(active), priced_unknown_dates=len(dates_unknown),
                  priced_unknown_issues=len(issues_unknown))
    return counts, spans, actions, gaps, boundaries, restored


def total(items, field):
    return sum(item[field] for item in items)


def grouped_origins(boundaries):
    """Соседние исходные границы с одинаковым результатом двух переносов"""
    fields = ("issue", "segment", "through", "local_factor", "final_factor",
              "from_close_factor", "first_unknown")
    amounts = ("rows", "marked", "unknown", "marked_unknown", "horizon",
               "priced", "days_unknown", "priced_unknown", "close_unknown", "close_priced_unknown")
    for keys, values in groupby(boundaries, lambda b: tuple(b[f] for f in fields)):
        group = list(values)
        yield dict(zip(fields, keys), first_signal=group[0]["signal"],
                   last_signal=group[-1]["signal"], origins=len(group),
                   **{name: total(group, name) for name in amounts})


def after_basis(boundaries, gaps):
    missing = {(g["issue"], g["next_signal"]): g["missed"] for g in gaps}
    for i, current in enumerate(boundaries):
        if current["last_quote"] != "BASIS":
            continue
        issue = current["issue"]
        following = boundaries[i+1] if i+1 < len(boundaries) else {}
        if following.get("issue") != issue:
            following = {}
        signal = following.get("signal")
        missed = missing.get((issue, signal), 0) if following else None
        if not following:
            status = "NO_NEXT_PATH"
        elif not following.get("first_old"):
            status = "NO_OLD"
        else:
            status = "OLD_AFTER_GAP" if missed else "OLD_CONTIGUOUS"
        yield dict(issue=issue, signal=current["signal"], through=current["last"],
                   next_signal=signal, next_start=following.get("first"), missed=missed,
                   first_old=following.get("first_old"), old=following.get("first_old_price"),
                   main=following.get("first_main"), observation=status,
                   carried_factor=current["local_factor"] if missed == 0 else None)


def summarize(counts, spans, actions, gaps, boundaries, restored):
    after = list(after_basis(boundaries, gaps))
    back = [r for r in after if r["first_old"]]
    intervals = [m for r in back if (m := r["missed"]) is not None]
    known = [r for r in actions if r["split"] is not None]
    basis = [r for r in restored if r["quote"] == "BASIS"]
    basis_keys = {(r["issue"], r["date"]) for r in basis}
    marked = total(spans, "marked")
    unlinked = total(spans, "marked_unknown")
    summary = {
        "source_sha": SOURCE, "scope": "S04_US_DEVELOPMENT",
        "first_session": min(s["first"] for s in spans),
        "last_session": max(s["last"] for s in spans),
        "panel": dict(counts, paths=len(boundaries), shared=total(spans, "shared")),
        "actions": dict(records=total(actions, "records"), keys=len(actions),
                        documented_rows=total(known, "records"), documented=len(known),
                        duplicated=sum(r["records"] == 2 for r in known),
                        ambiguous=len(actions) - len(known),
                        ambiguous_shared=sum(r["split"] is None and r["records"] == 2
                                             for r in actions)),
        "segment_start": dict(segments=len(spans), gaps=len(gaps),
                              ending_unknown=sum(s["factor_after"] is None for s in spans),
                              marked=marked, unknown=total(spans, "unknown"),
                              marked_unknown=unlinked, marked_known=marked-unlinked,
                              unmarked_unknown=total(spans, "unknown")-unlinked,
                              unmarked_known=counts["keys"]-marked-total(spans, "unknown")+unlinked),
        "path_start": dict(ending_unknown=sum(r["local_factor"] is None for r in boundaries),
                           checked=total(spans, "checked"), differences=total(spans, "differences"),
                           **{k: total(boundaries, k) for k in ("rows", "marked", "unknown",
                              "marked_unknown")}),
        "to_segment_end": dict(ending_unknown=sum(b["final_factor"] is None for b in boundaries),
                               from_close_unknown=sum(b["from_close_factor"] is None for b in boundaries),
                               **{k: total(boundaries, k) for k in ("horizon", "priced",
                                  "days_unknown", "priced_unknown", "close_unknown",
                                  "close_priced_unknown")}),
        "new_marks": dict(rows=len(restored), basis_rows=len(basis), basis_keys=len(basis_keys),
                          dates=len({d for _, d in basis_keys}), issues=len({i for i, _ in basis_keys}),
                          on_ambiguous_day=sum(r["split"] is None for r in basis),
                          reasons=dict(Counter(r["reason"] for r in basis)),
                          path_unknown=sum(r["path_factor"] is None for r in basis),
                          segment_unknown=sum(r["segment_factor"] is None for r in basis),
                          unknown_keys=len({(r["issue"], r["date"]) for r in basis
                                            if r["segment_factor"] is None})),
        "after_basis": dict(paths=len(after), outcomes=dict(Counter(r["observation"] for r in after)),
                            returns=len(back), issues=len({r["issue"] for r in back}),
                            dates=len({r["first_old"] for r in back}),
                            carry_unknown=sum(r["carried_factor"] is None for r in back),
                            main_present=sum(bool(r["main"]) for r in back),
                            min_missed=min(intervals, default=UNKNOWN),
                            max_missed=max(intervals, default=UNKNOWN)),
        "limits": {"broad_market_link": UNKNOWN, "account_years": 0, "required_years": 25,
                   "trading": "STOP", "execution": UNKNOWN, "source_completeness": UNKNOWN,
                   "historical_availability": UNKNOWN},
    }
    tables = {"segments": spans, "actions": actions, "gaps": gaps, "after_basis": after,
              "boundaries": list(grouped_origins(boundaries)), "new_marks": restored}
    return summary, tables


def analyze(folder):
    return summarize(*scan(read(folder / "paths.csv.gz"), read(folder / "events.csv.gz"),
                           read(folder / "overlay.csv")))


def write(root, out):
    summary, tables = analyze(root / ROOT / "shared")
    out.mkdir(parents=True, exist_ok=True)
    for name, records in tables.items():
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            for row in records:
                writer.writerow({k: UNKNOWN if v is None or v == "" else v
                                 for k, v in row.items()})
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(_module("chapter").render(summary, tables), encoding="utf-8")


if __name__ == "__main__":
    write(Path(sys.argv[1]), Path(sys.argv[2]))
