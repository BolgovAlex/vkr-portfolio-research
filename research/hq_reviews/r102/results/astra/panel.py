"""Входы по описи, окна доступности и раздельный контроль совместного состава"""

from collections import Counter, defaultdict
from datetime import date
import csv
import gzip
from hashlib import sha256
from pathlib import Path

from history import History, MINIMUM, Stop, shift, snapshot

BASE = "4afdfa727c84db6fefa8a0b36273502a7303264c"
MANIFEST = "0917216ac380957de7f62b538bb73ffb32f0c050b8685e1cb933ab0642eff7a7"
VARIANTS = {
    "train60": ("basic", None),
    "train60_strict": ("strict", None),
    "train60_cut2000": ("basic", "2000-01"),
    "strict_cut2000": ("strict", "2000-01"),
}
FLAGS = (*VARIANTS, "h60", "h60_strict")


def read(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as src:
        yield from csv.DictReader(src)


def verify(root):
    folder = Path(root) / "research/hq_reviews/r102"
    manifest = folder / "astra.sha256"
    if sha256(manifest.read_bytes()).hexdigest() != MANIFEST:
        raise Stop("Версия описи изменилась")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, file = line.split("  ")
        if sha256((Path(root) / file).read_bytes()).hexdigest() != expected:
            raise Stop(f"Не совпала версия {file}")
    return folder


def load(root):
    folder = verify(root)
    axis = list(read(folder.parent / "r101/shared/timeline.csv"))
    path = folder / "reference"
    ends, sizes = {}, {}
    for row in read(path / "calendar.csv"):
        day = date.fromisoformat(row["signal"]).isoformat()
        month = day[:7]
        if month in ends:
            raise Stop("Повтор календарного месяца")
        ends[month] = day
        if row["intervals"] != "":
            sizes[month] = int(row["intervals"])

    def split(name, required):
        parts = defaultdict(list)
        for row in read(path / (name + ".csv.gz")):
            month = row["signal"][:7]
            if month not in required or row["signal"] != ends[month]:
                raise Stop(f"Неверная сессия {name}")
            parts[month].append(row)
        for month in required:
            if len(parts[month]) != sizes[month]:
                raise Stop(f"Нарушена полнота среза {name} {month}")
        return parts

    source = split("series", sizes)
    snapshots = {m: snapshot(ends[m], source.pop(m)) for m in sizes}
    # Таблица правых границ читается только после фиксации всех групп и P
    outcomes = split("after", set(sizes) - {max(ends)})
    return axis, History(snapshots, ends, dict(outcomes))


def explain(signal, name, window):
    first = VARIANTS[name][1]
    unknown = [m for m, keys in window.past.items() if keys is None]
    cut = [m for m in unknown if first and m < first]
    observed = [len(keys) for keys in window.past.values() if keys is not None]
    thin = [m for m, keys in window.past.items() if keys is not None and len(keys) < MINIMUM]
    reasons = []
    if len(window.current) < MINIMUM:
        reasons.append("CURRENT_LT16")
    if len(unknown) > len(cut):
        reasons.append("NO_ORIGIN_OR_CHECK")
    if cut:
        reasons.append("CUT2000")
    if thin:
        reasons.append("PAST_LT16")
    return dict(signal=signal, variant=name, first=next(iter(window.past)),
                last=next(reversed(window.past)), observed=len(observed),
                unknown=len(unknown), first_unknown=next(iter(unknown), ""),
                last_unknown=unknown[-1] if unknown else "", excluded=len(cut),
                below16=len(thin), min_observed=min(observed, default=""),
                available_keys=sum(observed),
                status="READY" if window.ready else "UNKNOWN",
                reason="|".join(reasons))


def decisions(axis, archive):
    months, diagnostics = [], []
    for row in axis:
        if row["y25"] != "1":
            continue
        m = row["month"]
        if row["return_month"] != shift(m, 1):
            raise Stop("Неверная привязка периода управления")
        snap = archive.snapshots[m]
        record: dict[str, int | str] = {"month": m, "return_month": row["return_month"],
                                        "rows": len(snap.groups), "p_count": len(snap.p)}
        for name, (mode, first) in VARIANTS.items():
            w = archive.window(snap.signal, mode, first=first)
            record[name] = int(w.ready)
            diagnostics.append(explain(snap.signal, name, w))
        for name, mode in (("h60", "retained"), ("h60_strict", "strict")):
            n = archive.window(snap.signal, mode).common()
            record[name + "_count"] = n if n is not None else ""
            record[name] = int(n is not None and n >= MINIMUM)
        months.append(record)
    if [r["month"] for r in months] != [shift("1996-12", i) for i in range(300)]:
        raise Stop("Изменена ось решений")
    return months, diagnostics


def report(rows, flag):
    good = [r for r in rows if r[flag]]
    years = Counter(r["return_month"][:4] for r in good)
    longest = streak = 0
    for row in rows:
        streak = streak + 1 if row[flag] else 0
        longest = max(streak, longest)
    return dict(mode=flag, ready=len(good), first=good[0]["month"] if good else "",
                first_managed=good[0]["return_month"] if good else "",
                longest=longest, ending=streak, full_years=sum(n == 12 for n in years.values()),
                first_gap=next((r["month"] for r in rows if not r[flag]), ""))


def horizons(axis, archive, months):
    # Последнее закрытие 2021-12 не увеличивает число сигналов
    for n in (25, 35, 40, 50):
        target = [r["month"] for r in axis if r[f"y{n}"] == "1"]
        if target != [shift("2021-12", i) for i in range(-n * 12, 0)]:
            raise Stop("Изменено окно")
        raw = [m for m in target if m in archive.ends]
        covered = [m for m in target if m in archive.snapshots]
        first = target[0]
        required = [shift(first, i) for i in range(-61, -1)]
        known = [r for r in months if r["train60"]]
        extra = [m for m in covered if m < "1996-12"]
        for m in extra:
            if archive.window(archive.ends[m]).ready:
                raise Stop("Дополнительная дата достигла порога вне основного окна")
        yield dict(years=n, required=len(target), first=first, last=target[-1],
                   calendar=len(raw), no_calendar=len(target) - len(raw),
                   slices=len(covered), no_slice=len(target) - len(covered),
                   before_y25=len(extra), ready=len(known), missing_ready=len(target) - len(known),
                   first_history=required[0], last_history=required[-1],
                   no_history=sum(m not in archive.snapshots for m in required),
                   market_status="UNKNOWN", new_account_years=0)


def key_rows(snap, end, after):
    """Ретроспективный каталог. Чтение при решении допустимо только после month_end"""
    for k in snap.p:
        check = after[k.series]
        if check.adj_end:
            yield dict(signal=k.signal, series=k.series, spell=k.spell, month_end=end,
                       member_end=int(check.member_end), same_source_end=int(check.same_source_end),
                       strict=int(check.member_end and check.same_source_end))
