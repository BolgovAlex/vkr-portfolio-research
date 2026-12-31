"""Разбор архивных интервалов США без обучения, выбора портфеля или расчета счета"""

import csv
import json
import sys
from bisect import bisect_right
from collections import Counter
from datetime import date
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r126.results.sol_2.api import window
from r127.results.astra.api import examples
from r128 import feed
from r128.results.astra.api import NAMES, classify
from r128.results.astra import measures as m
from r128.results.astra import report
from r128.results.astra.chapter import section


INCLUDE = ("history", "funds", "early")
CONTROL = Path(__file__).resolve().parents[3] / "r127/acceptance/output"


def at_signal(rows, extra, end, signal, decision_at):
    """Стык с отобранным Sol 4 ответом, если время еще не проверено штабом"""
    try:
        if date.fromisoformat(end).isoformat() != end or date.fromisoformat(signal).isoformat() != signal:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("Граница или сигнал не являются датой ISO") from None
    if not "1991-12-31" <= end <= "2021-10-29" or not feed.FIRST <= signal <= feed.LAST or end >= signal:
        raise ValueError(f"{end} - история не завершена до {signal}")
    if extra is None:
        return classify(rows)
    if not isinstance(extra, dict) or extra.keys() - rows.keys():
        raise ValueError("Чужая метка в ответе Sol 4")
    accepted = {}
    for ticker, row in extra.items():
        if row is None:
            continue
        if not isinstance(row, dict) or "value" not in row:
            raise ValueError("Нарушена структура ответа Sol 4")
        if row.get("quarantine") or row["value"] is None:
            continue
        if row.get("label_end_date") not in (end, None):
            raise ValueError(f"Другая граница для ответа Sol 4 на {end}")
        if feed.usable_at(row, signal, decision_at):
            accepted[ticker] = row
    return classify(rows, accepted)


def calendar(asof):
    days, sessions = feed.dates(asof), feed.sessions(asof)
    plans = []
    for i, t in enumerate(days):
        if feed.FIRST <= t <= feed.LAST:
            spec = window(t, days[:i+1], sessions[:bisect_right(sessions, t)])
            dates = spec["pairs"]
            if len({x["start"] for x in dates}) != 60 or dates[-1]["end"] >= t:
                raise ValueError(f"{t} - границы 60 интервалов")
            plans.append(spec)
    return sessions, plans


def stream(pairs, sessions, root):
    """Доступ до последнего e включительно. Передать в examples только сессии по s"""
    frames = feed.frames(pairs[-1]["end"], root, include=INCLUDE, first=pairs[0]["start"])
    for spec, (prev, curr) in zip(pairs, pairwise(frames), strict=True):
        s, e = spec["start"], spec["end"]
        i, j = bisect_right(sessions, s), bisect_right(sessions, e)
        if (prev["day"] != s or curr["day"] != e or curr["span"] != sessions[i-1:j]
                or j-i != spec["sessions"] or i < 253 or sessions[i-253] != spec["first_session"]):
            raise ValueError(f"Неполный интервал {s} - {e}")
        rows = examples(prev, curr, sessions[:i])
        yield spec, rows, classify(rows)


def batch(asof, root):
    """60 пар одного сигнала, без лишних месяцев. Числа остаются в памяти"""
    if not feed.FIRST <= asof <= feed.LAST:
        raise ValueError(f"{asof} - вне сигналов")
    days, sessions = feed.dates(asof), feed.sessions(asof)
    pairs = window(asof, days, sessions)["pairs"]
    yield from stream(pairs, sessions, root)


def digest(rows, labels):
    # Контроль каждой строки исходного префикса, в Git не передается
    return sha256(json.dumps([rows, labels], sort_keys=True, allow_nan=False).encode()).digest()


def legacy(rows, labels):
    """Проверка счетчиков до требования согласия, с прежней базой R127"""
    c = Counter(members=len(rows))
    for ticker, r in rows.items():
        label = labels[ticker]
        full = r["full"] and r["identified"]
        if label["reason"] == "DISAGREEMENT":
            observed = {v for k, v in r["versions"].items() if k in NAMES and v is not None}
            c["opposite" if min(observed) < 0 < max(observed) else "zero_conflict"] += 1
        c["exits"] += r["leaving"]
        c["exit_known"] += r["leaving"] and label["known"] > 0
        c["missing"] += label["known"] == 0
        c["prior"] += label["known"] > 0
        c["any_full"] += full and label["known"] > 0
        for name in NAMES:
            if r["versions"][name] is not None:
                c[name] += 1
                c[name + "_full"] += full
    return c


def load_control(name):
    with (CONTROL / name).open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def check_controls(months, plans):
    """После построения примеров, без передачи контрольных чисел в classify"""
    for month, ref in zip(months, load_control("pairs.csv"), strict=True):
        keys = ["members", "exits", "exit_known", "missing", "prior", "any_full",
                *NAMES, *(n + "_full" for n in NAMES)]
        if (month["start"] != ref["start"] or month["end"] != ref["end"]
                or any(month["before"][k] != int(ref[k]) for k in keys)
                or int(ref["added"]) != 0):
            raise ValueError(f"Расхождение с pairs на {month['start']}")
    for i, (plan, ref) in enumerate(zip(plans, load_control("decisions.csv"), strict=True)):
        interval = months[i:i+60]
        values = {k: sum(x["before"][k] for x in interval) for k in ("members", "missing", "exits")}
        for name in (*NAMES, "any"):
            values[name + "_empty"] = sum(x["before"][name + "_full"] == 0 for x in interval)
        if (plan["asof"] != ref["day"] or interval[0]["start"] != ref["first"]
                or interval[-1]["end"] != ref["last_end"] or int(ref["added"]) != 0
                or any(int(ref[k]) != v for k, v in values.items())):
            raise ValueError(f"Расхождение с decisions на {plan['asof']}")
    priority = load_control("priority.csv")
    order = sorted(months, key=lambda x: (-x["before"]["missing"], x["start"]))
    if len(priority) != 92 or any(
        p["start"] != item["start"] or p["end"] != item["end"]
        or int(p["missing"]) != item["before"]["missing"]
        for p, item in zip(priority, order[:92], strict=True)
    ):
        raise ValueError("Состав приоритетных интервалов R127")
    return {p["start"] for p in priority}


def assemble(root):
    if tuple(feed.NAMES) != NAMES:
        raise ValueError("Изменились версии history")
    prefix = {p["start"]: digest(rows, labels) for p, rows, labels in batch(feed.FIRST, root)}
    sessions, plans = calendar(feed.LAST)
    pairs = plans[0]["pairs"] + [p["pairs"][-1] for p in plans[1:]]
    if len(plans) != 300 or len(pairs) != 359 or len(set(p["start"] for p in pairs)) != 359:
        raise ValueError("Нарушена длина ряда США")
    months = []
    for i, (p, rows, labels) in enumerate(stream(pairs, sessions, root)):
        if i < 60 and prefix[p["start"]] != digest(rows, labels):
            raise ValueError(f"Нарушена изоляция префикса на {p['start']}")
        if i >= 59 and plans[i-59]["pairs"] != pairs[i-59:i+1]:
            raise ValueError(f"Нарушен состав окна по {p['end']}")
        months.append(dict(**p, counts=m.tally(rows, labels), before=legacy(rows, labels)))
    priority = check_controls(months, plans)
    for x in months:
        x["priority"] = x["start"] in priority
    return months, plans


def write(out, summary, tables):
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: "UNKNOWN" if v is None else v for k, v in row.items()})
    (out / "section.md").write_text(section(summary, tables), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                      encoding="utf-8")


def main(root, out, data):
    if root.resolve() / "research/hq_reviews/r128" != Path(__file__).resolve().parents[2]:
        raise ValueError("Корень R128")
    months, plans = assemble(data)
    tables = report.build(months, plans)
    summary = report.results(tables, months, plans)
    write(out, summary, tables)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
