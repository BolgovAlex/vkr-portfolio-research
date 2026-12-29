"""R101 Astra. Статический расчет доступности признаков и меток на сигнале"""

from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from training import MASKS, OBSERVED, TrainingIndex, decision, eligible, shift, utc

BASE = "2ec9bf49070d267c1ad6178c09c402a0d7a87e31"
PIN = "cd005bb1df728d45103cd879ca20c624e6c50fddd48b2ddc92169eec5175dd58"
DIR = "research/hq_reviews/r101"
SIZES = (25, 35, 40, 50)
SHORT = {"price7": "price", "market4": "market", "full5": "full"}


def load(repo):
    def checked(path, expected):
        content = (repo/path).read_bytes()
        if hashlib.sha256(content).hexdigest() != expected:
            raise ValueError("SHA-256 "+path)
        return content.decode("utf-8")

    hashes = {}
    for line in checked(DIR+"/astra.sha256", PIN).splitlines():
        digest, name = line.split()
        hashes[name] = digest
    tables = {}
    for name in ("signals", "feedback", "cohorts", "timeline"):
        path = DIR+("/reference/" if name == "cohorts" else "/shared/")+name+".csv"
        tables[name] = list(csv.DictReader(io.StringIO(checked(path, hashes[path]))))
    return tables


def calendar(rows):
    if len(rows) != 600:
        raise ValueError("Размер календаря")
    for i, r in enumerate(rows):
        if (r["month"] != shift("1971-12", i) or r["return_month"] != shift("1972-01", i)
                or any(int(r["y"+str(n)]) != (i >= 600-12*n) for n in SIZES)):
            raise ValueError("Нарушена ось решений")


def snapshot(index, month, mask):
    at = index.time(month)
    blank = dict(current=None, examples=None, dates=None, issues=None, good_dates=None,
                 status="UNKNOWN", any60="UNKNOWN", any60_lag2="UNKNOWN", block_missing=None,
                 block_thin=None, first_gap="", missing_dates="", thin_dates="", first_gap_examples=None,
                 latest_block_examples=None, common=None, current_sha256="", train_sha256="",
                 reason="NO_CUTOFF")
    if at is None:
        return blank
    selection = index.select(at, mask, month=month)
    d = decision(selection)
    reason = selection.reason
    if not reason and selection.current is not None and len(selection.current) < 16:
        reason = "CURRENT_LT16"
    if not reason and d["first_gap"]:
        g = d["first_gap"]
        reason = "HISTORY_UNKNOWN" if g not in selection.history or g in selection.incomplete else "HISTORY_LT16"
    last = shift(month, -2)
    latest = selection.history.get(last)
    return dict(current=None if selection.current is None else len(selection.current),
                latest_block_examples=len(latest) if latest is not None and last not in selection.incomplete else None,
                examples=len(selection.keys), dates=sum(bool(x) for x in selection.history.values()),
                issues=len({k for _, k in selection.keys}), **d, current_sha256=selection.current_sha256,
                train_sha256=selection.sha256, reason=reason)


def months(index, timeline) -> list[dict]:
    calendar(timeline)
    rows = []
    for t in timeline:
        m = t["month"]
        clock = index.time(m)
        c = index.cohorts.get(m, {})
        r: dict = dict(month=m, return_month=t["return_month"], signal_date=c.get("signal_date", ""),
                 cutoff=clock.isoformat() if clock else "", cohort=c.get("membership_cohort", ""),
                 expected=c.get("expected_cohort_positions", ""), source="OK" if clock else "UNKNOWN",
                 block_start=shift(m, -61), block_end=shift(m, -2))
        for mask in MASKS:
            r.update({mask+"_"+k: v for k, v in snapshot(index, m, mask).items()})
        rows.append(r)
    return rows


def audit(index, panel):
    """Только после фиксации выборок. Исходы той же даты не поступают в select"""
    status = Counter()
    observed = Counter()
    released = Counter()
    for k, r in index.signals.items():
        m = k[0][:7]
        label = index.feedback.get(k, {})
        state = label.get("status") or "UNKNOWN"
        if index.time(m) is None or k[0] != index.cohorts[m]["signal_date"]:
            continue
        for mask in MASKS:
            if eligible(r, mask) is not True:
                continue
            status[mask, state, m <= "2021-11"] += 1
            if (state in OBSERVED and label.get("available_at_utc") and label.get("label_end_date")
                    and k[0] < label["label_end_date"] <= utc(label["available_at_utc"]).date().isoformat()):
                observed[mask, m] += 1
                released[mask, m, utc(label["available_at_utc"])] += 1

    rows = []
    for r in panel:
        m = r["month"]
        for mask in MASKS:
            p = mask+"_"
            current, ready = r[p+"current"], r[p+"examples"]
            row: dict = dict(month=m, mask=mask, status="UNKNOWN", past_observed=None,
                       past_immature=None, current_unreleased=None, current_unobserved=None,
                       wrong_total=None, excess=None, at_22_equal=None)
            if current is not None and ready is not None:
                at = utc(r["cutoff"])
                # Для заднего взгляда считаем только опубликованные наблюдаемые прокси
                total = sum(v for (name, origin, _), v in released.items() if name == mask and origin < m)
                immature = sum(v for (name, origin, time), v in released.items()
                               if name == mask and origin < m and time >= at)
                own = sum(v for (name, origin, time), v in released.items()
                          if name == mask and origin == m and time >= at)
                if total-immature != ready:
                    raise ValueError("Сверка доступных примеров "+m+" "+mask)
                row.update(status="OK", past_observed=total, past_immature=immature,
                           current_unreleased=own, current_unobserved=current-observed[mask, m],
                           wrong_total=total+own, excess=immature+own,
                           at_22_equal=released[mask, shift(m, -1), at.replace(hour=22)])
            rows.append(row)
    states = [dict(mask=mask, label_status=label, in_decision_axis=int(on_axis), count=count)
              for (mask, label, on_axis), count in sorted(status.items())]
    return rows, states


def diagnostics(index, panel):
    rows, labels = audit(index, panel)
    # Отдельная широкая таблица не нужна функции отбора
    by_month = {r["month"]: dict(month=r["month"]) for r in panel}
    for r in rows:
        by_month[r["month"]].update({r["mask"]+"_"+k: v for k, v in r.items() if k not in ("mask", "month")})
    return list(by_month.values()), labels


def analyze(tables) -> dict[str, list[dict]]:
    from periods import compare_width, horizons, periods, supply
    index = TrainingIndex(tables["cohorts"], tables["signals"], tables["feedback"])
    panel = months(index, tables["timeline"])
    windows, needs = horizons(panel, SIZES, SHORT)
    leakage, labels = diagnostics(index, panel)
    annual = periods(panel, [(y, y) for y in range(1972, 2022)])
    crises = periods(panel, [(2000, 2002), (2007, 2009), (2020, 2020)])
    return dict(months=panel, windows=windows, warmup=needs, years=annual, crises=crises,
                leakage=leakage, labels=labels, width=compare_width(panel),
                supply=supply(panel, windows, index))


def summary(tables, result) -> dict:
    from periods import by_mask
    panel = result["months"]
    last = panel[-1]
    diagnostic = {}
    for mask in MASKS:
        p = mask+"_"
        leaks = [r for r in result["leakage"] if r[p+"status"] == "OK"]
        stats = by_mask(panel, mask)
        stats.update(past_immature=sum(r[p+"past_immature"] for r in leaks),
                     own_immature=sum(r[p+"current_unreleased"] for r in leaks),
                     own_unobserved=sum(r[p+"current_unobserved"] for r in leaks),
                     at_22_equal=sum(r[p+"at_22_equal"] for r in leaks),
                     last_cutoff={k: last[p+k] for k in ("current", "examples", "dates", "issues",
                                                         "common", "current_sha256", "train_sha256")})
        diagnostic[mask] = stats
    axis = {r["month"] for r in panel}
    active = [r for r in tables["signals"] if r["signal_date"][:7] in axis]
    return dict(base=BASE, manifest_sha256=PIN, role="astra", months=len(panel),
                raw_signal_months=len({r["signal_date"][:7] for r in tables["signals"]}),
                input_months=sum(r["source"] == "OK" for r in panel),
                signal_keys=len(active), masks=diagnostic,
                price2_not_price7=sum(r["price2"] == "1" and r["price7"] != "1" for r in active),
                price7_not_price2=sum(r["price7"] == "1" and r["price2"] != "1" for r in active),
                training_run="STOP", trading_run="STOP", new_market_account_years=0,
                verified_broad_market_years=0, market_status="UNKNOWN", joint_matrix="UNKNOWN",
                forecast_quality="UNKNOWN", status="KEY_DIAGNOSTIC_ONLY",
                limitations=["Частичные когорты, знаменатель широкого рынка неизвестен",
                             "Флаги и сроки S03 без доходностей и подтверждения исторических версий",
                             "Готовность месяца не доказывает совместную матрицу и ведение счета"])


def run(repo, out):
    from astra_text import section
    tables = load(repo)
    result = analyze(tables)
    info = summary(tables, result)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in result.items():
        with (out/(name+".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out/"summary.json").write_text(json.dumps(info, sort_keys=True, indent=2, ensure_ascii=False)
                                    +"\n", encoding="utf-8")
    (out/"section.md").write_text(section(result, info), encoding="utf-8")
    return info


if __name__ == "__main__":
    print(run(Path(sys.argv[1]), Path(sys.argv[2]))["status"])
