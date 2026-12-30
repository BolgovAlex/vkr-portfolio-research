"""R114 Astra. Покрытие исторических пар, без оценок доходности и обучения"""

from collections import Counter, deque
import csv
from datetime import date
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
REVIEW = Path("research/hq_reviews/r114")
BASE = "99eb514a275b962153243f241e2fde3c9a30f5d4"
MANIFEST = "673b378534776947e9b3d4cb9a5d83b24ecea9af801920236604dfc42e0dea0c"
MODES = ("p", "q")
PERIODS = {
    "main_300": ("1997-01", "2021-12"),
    "first_299": ("1997-01", "2021-11"),
    "last_1": ("2021-12", "2021-12"),
    "years_35": ("1987-01", "2021-12"),
    "years_40": ("1982-01", "2021-12"),
    "years_50": ("1972-01", "2021-12"),
}


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require(ok, reason):
    if not ok:
        raise ValueError(f"STOP {reason}")


def verify(root):
    manifest = root / REVIEW / "astra.sha256"
    require(sha256(manifest.read_bytes()).hexdigest() == MANIFEST, "manifest")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        require(sha256((root / name).read_bytes()).hexdigest() == digest, "input checksum")


def stamp(number):
    year, m = divmod(number, 12)
    return f"{year:04}-{m+1:02}"


def read(path):
    with path.open(encoding="utf-8", newline="") as file:
        yield from csv.DictReader(file)


def snapshot(api, rows):
    """Только текущие три площадки. Их коды не переносятся в прошлые месяцы"""
    require(len(rows) == 3 and {r["venue"] for r in rows} == {"1", "2", "3"}, "venues")
    require(len({(r["month"], r["signal"]) for r in rows}) == 1, "signal key")
    result = {}
    for field in ("full", "p9", "q9", "p72", "q72"):
        values = [api.count(r[field]) for r in rows]
        if None in values:
            require(field != "full" and values.count(None) == 3, "partial history")
            result[field] = None
        else:
            result[field] = sum(values)
    for fields in (("full", "q9", "p9", "p72"), ("q9", "q72", "p72")):
        known = [result[k] for k in fields if result[k] is not None]
        require(known == sorted(known, reverse=True), "inconsistent history counts")
    return dict(month=rows[0]["month"], signal=rows[0]["signal"], **result)


def inputs(api, folder):
    history = list(read(folder / "history.csv"))
    labels = list(read(folder / "labels.csv"))
    require(len(history) == 1800 and len(labels) == 600, "calendar size")
    snapshots = []
    for i in range(600):
        t = 1972*12+i
        snap = snapshot(api, history[3*i:3*i+3])
        require(snap["month"] == stamp(t) and snap["signal"][:7] == stamp(t-1), "signal order")
        date.fromisoformat(snap["signal"])
        require(labels[i]["month"] == snap["month"], "month alignment")
        snapshots.append(snap)
    return snapshots, labels


def decision(api, snap, labels, mode):
    """Пригодность отбора на t и истории на s имеют разные знаменатели"""
    month = snap["month"]
    t = api.month_id(month)
    data = api.training(month, labels, mode)
    ok = data["status"] == "OK"
    nine, long = snap[mode+"9"], snap[mode+"72"]
    reason = ""
    if not ok:
        reason = "BEFORE_CALENDAR" if t-61 < 1972*12 else "INCOMPLETE_HISTORY"
    return dict(month=month, signal=snap["signal"], mode=mode,
                first_s=stamp(t-61), last_s=stamp(t-2), **data, reason=reason,
                missing=data["features"]-data["labels"] if ok else None,
                if_drop_left=data["labels"]-data["left"] if ok else None,
                full=snap["full"], today9=nine, today72=long,
                lost_by_72=nine-long if long is not None and nine is not None else None,
                history_reason="BEFORE_9" if nine is None else "BEFORE_72" if long is None else "")


def windows(api, folder, snapshots, labels):
    """Сверка с отдельными файлами, в которых нет ни одной последующей строки"""
    results, checks = [], []
    lines = {k: (folder/f"{k}.csv").read_bytes().splitlines(keepends=True)
             for k in ("history", "labels")}
    with TemporaryDirectory() as temp:
        features_path = Path(temp)/"history.csv"
        pairs_path = Path(temp)/"labels.csv"
        for i, snap in enumerate(snapshots):
            # До t включительно у признаков, до t−2 включительно у исходов
            features_path.write_bytes(b"".join(lines["history"][:1+3*(i+1)]))
            pairs_path.write_bytes(b"".join(lines["labels"][:1+max(0, i-1)]))
            current = snapshot(api, list(deque(read(features_path), maxlen=3)))
            prefix = list(read(pairs_path))
            require(current == snap and len(prefix) == max(0, i-1), "prefix")
            # Для t−1 и t задаем только календарные ключи и заведомо неверные счетчики
            poison = [dict(month=v["month"], **{f"{mode}_{col}": "FORBIDDEN"
                      for mode in MODES for col in ("features", "label", "left")})
                      for v in snapshots[max(0, i-1):i+1]]
            for mode in MODES:
                original = decision(api, snap, labels, mode)
                cut = decision(api, current, prefix, mode)
                changed = decision(api, current, prefix+poison, mode)
                require(original == cut == changed, "future dependence")
                results.append(original)
                checks.append(dict(month=snap["month"], mode=mode, status=original["status"],
                                   history_rows=3*(i+1), label_rows=len(prefix),
                                   prefix_end=prefix[-1]["month"] if prefix else "",
                                   poisoned=len(poison), prefix_equal=int(original == cut),
                                   poisoned_equal=int(original == changed)))
    return results, checks


def retrospective(api, snapshots, labels):
    """Сверка исходов на их собственных датах, отдельно от вызова на t"""
    result = []
    for i, (snap, row) in enumerate(zip(snapshots, labels, strict=True)):
        require(row["signal"] == snap["signal"] and row["end"][:7] == row["month"], "outcome dates")
        require(date.fromisoformat(row["end"]) > date.fromisoformat(row["signal"]), "end")
        if i+1 < len(labels):
            require(row["end"] == snapshots[i+1]["signal"], "boundaries")
        for mode in MODES:
            f, y, left = api.counts(row, mode)
            require(f == snap[mode+"9"], "historical features")
            ok = None not in (f, y, left)
            result.append(dict(month=row["month"], mode=mode, end=row["end"],
                               status="OK" if ok else "UNKNOWN", reason="" if ok else "BEFORE_9",
                               features=f, labels=y, left=left, missing=f-y if ok else None,
                               if_drop_left=y-left if ok else None))
        if result[-1]["status"] == result[-2]["status"] == "OK":
            for k in ("features", "labels", "left"):
                require(result[-2][k] <= result[-1][k], "mode nesting")
    return result


def periods(api, windows, outcomes):
    """Месяц s может войти в окна от s+2 до s+61, ровно один раз в каждое"""
    stats, actual = [], []
    for mode in MODES:
        decisions = [v for v in windows if v["mode"] == mode]
        pairs = [v for v in outcomes if v["mode"] == mode]
        for name, (start, end) in PERIODS.items():
            selected = [v for v in decisions if start <= v["month"] <= end]
            ready = [v for v in selected if v["status"] == "OK"]
            first, last = ready[0]["month"], ready[-1]["month"]
            require(len(ready) == api.month_id(last)-api.month_id(first)+1, "training gap")
            years = Counter(v["month"][:4] for v in ready)
            use = "uses_"+name
            for v in pairs:
                s = api.month_id(v["month"])
                lo = max(api.month_id(first), s+2)
                hi = min(api.month_id(last), s+61)
                v[use] = max(0, hi-lo+1)
            used = [v for v in pairs if v[use]]
            require(all(v["status"] == "OK" for v in used), "unknown pair month")
            require(sum(v[use] for v in used) == len(ready)*60, "window width")
            summary = dict(period=name, mode=mode, start=start, end=end, requested=len(selected),
                           available=len(ready), unknown=len(selected)-len(ready), first=first,
                           complete_years=sum(n == 12 for n in years.values()),
                           first_s=used[0]["month"], last_s=used[-1]["month"],
                           unique_months=len(used), month_uses=len(ready)*60)
            for field in ("features", "labels", "missing", "left", "if_drop_left"):
                distinct = sum(v[field] for v in used)
                repeated = sum(v[field]*v[use] for v in used)
                require(repeated == sum(v[field] for v in ready), "multiplicity")
                summary["unique_"+field] = distinct
                summary["uses_"+field] = repeated
            require(min(v["minimum"] for v in ready) == min(v["labels"] for v in used), "min label")
            summary["signals_with_left"] = sum(v["left"] > 0 for v in ready)
            summary["max_left"] = max(v["left"] for v in ready)
            summary["min_window_labels"] = min(v["labels"] for v in ready)
            summary["min_window_dates"] = " ".join(
                v["month"] for v in ready if v["labels"] == summary["min_window_labels"])
            summary["min_month_labels"] = min(v["labels"] for v in used)
            summary["min_month_dates"] = " ".join(
                v["month"] for v in used if v["labels"] == summary["min_month_labels"])

            # На t доступны разные длины истории. Их потери сравниваются на одних датах
            nine = [v for v in selected if v["today9"] is not None]
            long = [v for v in selected if v["today72"] is not None]
            summary.update(first9=nine[0]["month"], first72=long[0]["month"],
                           months9=len(nine), months72=len(long), months_training_before72=sum(
                               v["today72"] is None for v in ready),
                           min9=min(v["today9"] for v in nine),
                           min72=min(v["today72"] for v in long),
                           full_on9=sum(v["full"] for v in nine),
                           today9=sum(v["today9"] for v in nine),
                           today9_on72=sum(v["today9"] for v in long),
                           today72=sum(v["today72"] for v in long),
                           lost_by_72=sum(v["lost_by_72"] for v in long))
            stats.append(summary)

            # Независимый знаменатель по фактическим s внутри запрошенного календаря
            direct = [v for v in pairs if start <= v["month"] <= end and v["status"] == "OK"]
            actual.append(dict(period=name, mode=mode, start=start, end=end, observed_months=len(direct),
                               unknown_months=len(selected)-len(direct),
                               **{field: sum(v[field] for v in direct)
                                  for field in ("features", "labels", "missing", "left", "if_drop_left")}))
    return stats, actual


def analyze(root):
    verify(root)
    api = load("api")
    folder = root / REVIEW / "shared"
    snapshots, labels = inputs(api, folder)
    decisions, checks = windows(api, folder, snapshots, labels)
    observed = retrospective(api, snapshots, labels)
    stats, actual = periods(api, decisions, observed)
    for mode in MODES:
        direct = {v["period"]: v for v in actual if v["mode"] == mode}
        require(direct["main_300"]["features"] == 968556
                and direct["first_299"]["features"] == 965185, "calendar base")
        for field in ("features", "labels", "missing", "left", "if_drop_left"):
            require(direct["main_300"][field] == direct["first_299"][field]+direct["last_1"][field],
                    "December split")
    summary = dict(role="astra", revision=BASE, manifest_sha256=MANIFEST,
                   inputs=["shared/labels.csv", "shared/history.csv"],
                   unit="issue and historical month", eligible_s=["t-61", "t-2"],
                   modes={"p": "positive boundary prices", "q": "quote estimates allowed"},
                   signals=len(snapshots), periods=stats, outcome_periods=actual,
                   isolation=dict(comparisons=len(checks),
                                  prefix_equal=sum(r["prefix_equal"] for r in checks),
                                  poisoned_equal=sum(r["poisoned_equal"] for r in checks),
                                  two_poisoned=sum(r["poisoned"] == 2 for r in checks),
                                  one_poisoned=sum(r["poisoned"] == 1 for r in checks)),
                   unavailable={mode: dict(Counter(v["reason"] for v in decisions
                                                if v["mode"] == mode and v["status"] == "UNKNOWN"))
                                for mode in MODES},
                   examples=[v for v in decisions if v["month"] in
                             ("1977-10", "1977-11", "1978-01", "1997-01", "2021-12")],
                   publication_time="UNKNOWN", price_label_R113="UNKNOWN",
                   model_training="STOP", market_run="STOP", account_years_completed=0)
    return dict(windows=decisions, isolation=checks, historical=observed,
                periods=stats, outcome_periods=actual), summary


def main(root, out):
    tables, summary = analyze(root)
    section = load("chapter").render(tables, summary)
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    payload = json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    (out / "summary.json").write_text(payload+"\n", encoding="utf-8", newline="\n")
    (out / "section.md").write_text(section.rstrip()+"\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
