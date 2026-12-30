"""Показать срез выпуска по сведениям, разрешенным на дату сигнала."""

import argparse
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


TASK = Path("research/hq_reviews/r111")
ROLE = Path(__file__).resolve().parent


def load(name):
    spec = spec_from_file_location(name, ROLE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def state(t, dates, flags, ready, selection):
    day = dates[t]
    months = selection.history(t)
    signal, cutoff = day["signal"], day["cutoff"]
    keys = None
    reason = None
    if signal is None:
        status, reason = "NO_PANEL", "NO_SIGNAL"
    elif t not in flags:
        status, reason = "UNKNOWN", "CURRENT_FEATURE_MONTH_ABSENT"
    else:
        keys = selection.choose(t, flags, ready, cutoff, "price7")
        if keys is None:
            earliest = min(m for m in dates if m <= t and dates[m]["signal"] is not None)
            if months.start < earliest:
                status, reason = "WARMUP", "INSUFFICIENT_CALENDAR"
            else:
                status, reason = "UNKNOWN", "HISTORY_FEATURE_MONTH_ABSENT"
        elif len(keys) < selection.SIZE:
            status, reason = "THIN", "FEWER_THAN_16"
        else:
            status = "READY"
    return dict(status=status, reason=reason, keys=keys)


def snapshot(t, group, dates, flags, ready, selection):
    day = dates[t]
    months = selection.history(t)
    result = state(t, dates, flags, ready, selection)
    cuts = selection.groups(result["keys"])
    return dict(
        t=t, month=day["month"], return_month=day["return_month"],
        signal=day["signal"].isoformat() if day["signal"] is not None else None,
        cutoff=day["cutoff"].isoformat() if day["cutoff"] is not None else None,
        group=group, status=result["status"], reason=result["reason"],
        history_from=months.start, history_to=months.stop - 1,
        history_months_used=len(months) if result["keys"] is not None else None,
        history_from_month=dates[months.start]["month"] if months.start in dates else None,
        history_to_month=dates[months.stop - 1]["month"] if months.stop - 1 in dates else None,
        price7=len(result["keys"]) if result["keys"] is not None else None,
        keys=cuts.get(group),
    )


def pick_at(repo, t, group, frame, selection):
    path = repo / TASK / "frame"
    dates = frame.calendar(path / "calendar.csv", through=t)
    months = set(selection.history(t))
    flags = frame.features(path / "features.csv.gz", months | {t})
    cutoff = dates[t]["cutoff"]
    ready = frame.timing(path / "timing.csv.gz", dates, months, cutoff) if cutoff is not None else {}
    return snapshot(t, group, dates, flags, ready, selection)


EXPLANATIONS = {
    "NO_SIGNAL": "На эту дату месячная панель отсутствует",
    "CURRENT_FEATURE_MONTH_ABSENT": "Нет строки месяца самого сигнала",
    "INSUFFICIENT_CALENDAR": "До начала панели не хватает календарной истории",
    "HISTORY_FEATURE_MONTH_ABSENT": "Отсутствует целый месяц требуемой истории",
    "FEWER_THAN_16": "В полном пуле меньше 16 выпусков",
}


def render(view):
    signal = view["signal"] or "UNKNOWN"
    lines = [
        f"{view['month']}, t={view['t']}, сигнал {signal}, группа {view['group']}",
        f"{view['status']}, окно {view['history_from']}..{view['history_to']} включительно",
    ]
    if view["keys"] is None:
        lines.append(EXPLANATIONS[view["reason"]])
        if view["price7"] is not None:
            lines.append(f"В пуле price7 {view['price7']} выпусков")
    else:
        lines.append(f"Отсечка {view['cutoff']}, в пуле price7 {view['price7']} выпусков")
        lines.extend(f"{slot:2}  {key}" for slot, key in enumerate(view["keys"]))
    return "\n".join(lines) + "\n"


def main():
    frame, selection = load("inputs"), load("selection")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--t", required=True, type=int, choices=range(frame.FIRST, frame.LAST + 1), metavar="300..599")
    parser.add_argument("--group", required=True, choices=selection.GROUPS)
    parser.add_argument("--json", action="store_true", help="машинная запись среза")
    args = parser.parse_args()
    try:
        view = pick_at(Path.cwd(), args.t, args.group, frame, selection)
    except ValueError as error:
        message = str(error)
        status = "UNKNOWN" if message.startswith("UNKNOWN ") else "STOP"
        if args.json:
            print(json.dumps(dict(t=args.t, group=args.group, status=status, reason=message), ensure_ascii=False))
        else:
            print(message if message.startswith(status + " ") else f"{status} {message}")
        return 2
    if args.json:
        print(json.dumps(view, ensure_ascii=False, indent=2))
    else:
        print(render(view), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
