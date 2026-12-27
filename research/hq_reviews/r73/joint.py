"""Связь относительного порядка, границ цены и просадки без операций счета"""
from collections import defaultdict
from itertools import combinations
from copy import deepcopy
from fractions import Fraction as F
import csv
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r72"
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
LAYOUT = OLD.parent / "r71/layout"
MODES = ("source", "0", "1", "2")


def need(ok, *msg):
    if not ok:
        raise ValueError(msg)


def module(role):
    base = OLD / "results" / role
    spec = importlib.util.spec_from_file_location("r72_" + role, base / "adapter.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    example = json.loads((base / "output/example.json").read_bytes())
    original = deepcopy(example["request"])
    response = mod.process(example["request"])
    need(example["response"] == response and example["request"] == original, "example", role)
    return mod.process


def call(services, role, op, expected="OK", **kwargs):
    request = dict(op=op, **kwargs)
    original = deepcopy(request)
    answer = services[role](request)
    need(request == original, "mutation", role)
    need(json.loads(json.dumps(answer, allow_nan=False)) == answer, "json", role)
    need(answer["status"] == expected, role, expected, answer.get("reason", ""))
    if expected != "OK":
        need(answer.get("reason"), "reason", role)
    return answer


def read(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def save(out, name, rows):
    with (out / (name + ".csv")).open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)



def sign(x):
    return int(x > 0) - int(x < 0)


def index(rows, *columns):
    result = {tuple(r[k] for k in columns): r for r in rows}
    need(len(result) == len(rows), "duplicate", columns)
    return result


def inputs(services):
    triple = ("signal", "date", "security_id")
    events = index(read(LAYOUT / "events.csv"), *triple)
    options = index(read(LAYOUT / "conditional.csv"), *triple)
    factors = index(read(LAYOUT.parent / "factors/scale.csv"), "regime", "date")
    prices = index(read(OLD / "prices/prices.csv"), "phase", *triple)
    active = index(read(LAYOUT / "universe.csv"), "signal", "security_id")
    quotes, gaps = {}, []
    for (phase, s, d, sid), row in prices.items():
        key = (s, d, sid)
        query = dict(signal=s, date=d, security_id=sid)
        if phase == "conditional_close":
            need(key in options and prices[("close", *key)]["status"] == "UNKNOWN", "proposal", key)
            call(services, "sol_4", "pick", "STOP", phase=phase, regime="source",
                 scale="1", row=row, **query)
            continue
        if phase == "close":
            linked = call(services, "sol_3", "event_map", base_status=row["status"],
                          event=events.get(key), proposal=options.get(key), **query)
            need(linked["candidate"] is (key in options) and linked["base_status"] == row["status"], key)
            if row["status"] == "UNKNOWN":
                gaps.append(dict(**query, active=active[s, sid]["active"], event=int(key in events),
                                 candidate=int(linked["candidate"]), status="UNKNOWN"))
        for mode in MODES:
            scale = "1" if mode == "source" else factors[mode, d]["scale"]
            found = call(services, "sol_4", "pick", row["status"], phase=phase, regime=mode,
                         scale=scale, row=row, **query)
            value = None
            if row["status"] == "OK":
                value = found["cents"]
                need(type(value) is int and value == round(F(scale) * int(row["source_cents"])), key)
            quotes[mode, phase, s, d, sid] = value
    need(len(gaps) == 43 and sum(r["candidate"] for r in gaps) == len(options) == 3, "missing")
    need(all(("close", *k) in prices for k in events), "event key")
    return quotes, active, gaps


def window(services, quotes, mode, days, sid):
    s, d, end = days[0], days[1], days[-1]
    first = quotes[mode, "signal", s, s, sid]
    following = quotes[mode, "execution", s, d, sid]
    values = [first] + [quotes[mode, "close", s, day, sid] for day in days[1:]]
    need(following == values[1] and None not in (first, following, values[-1]), "active boundaries", s, sid)
    flag = call(services, "sol_1", "band", first=first, last=following)
    bp = F((following-first)*10000, first)
    band = "ABOVE" if bp > 500 else "BELOW" if bp < -500 else "INSIDE"
    need(flag["band"] == band and F(flag["change_bp"]) == bp and
         F(flag["lower_bp"]) == bp+500 and F(flag["upper_bp"]) == 500-bp, "band", s, sid)
    pts = [dict(date=date, cents=p) for date, p in zip(days, values, strict=True)]
    status = "UNKNOWN" if None in values else "OK"
    answer = call(services, "sol_2", "windows", status, points=pts)
    gross = F(values[-1], first)
    out = dict(mode=mode, signal=s, end=end, security_id=sid, first_cents=first, last_cents=values[-1],
               step_bp=str(bp), band=band, gross=str(gross), path=status, drawdown="", peak="",
               trough="", recovery="", gain_with_drop="")
    if status == "OK":
        losses = [1-F(p, max(values[:i+1])) for i, p in enumerate(values)]
        worst = max(losses)
        low = losses.index(worst)
        high = values.index(max(values[:low+1]))
        back = next((days[i] for i in range(low+1, len(days)) if values[i] >= values[high]), None) if worst else None
        need(F(answer["gross"]) == gross and F(answer["drawdown"]) == worst
             and (answer["peak"], answer["trough"], answer["recovery"]) == (days[high], days[low], back),
             "path", s, sid)
        out.update(drawdown=str(worst), peak=days[high], trough=days[low], recovery=back or "",
                   gain_with_drop=int(gross > 1 and worst > F(1, 20)))
    return out


def compare(services, group, baseline, reference):
    now = {r["security_id"]: r for r in group}
    pairs = flips = ties = 0
    for a, b in combinations(group, 2):
        hit = call(services, "astra", "relative", x0=a["first_cents"], x1=a["last_cents"],
                   y0=b["first_cents"], y1=b["last_cents"])
        x, y = a["security_id"], b["security_id"]
        ratio = F(a["gross"]) / F(b["gross"])
        original = F(baseline[x]["gross"]) / F(baseline[y]["gross"])
        tag = "source" if a["mode"] == "source" else "m" + a["mode"]
        key = a["signal"], tag, x, y
        need(F(hit["ratio"]) == ratio == F(reference[key]["ratio"]) and hit["sign"] == sign(ratio-1), key)
        pairs += 1
        flips += (ratio-1)*(original-1) < 0
        ties += ratio == 1
    complete = [r for r in group if r["path"] == "OK"]
    need(now.keys() == baseline.keys() and
         all(r["path"] == baseline[k]["path"] for k, r in now.items()), "composition")
    return dict(signal=group[0]["signal"], mode=group[0]["mode"], active=len(group), pairs=pairs, inversions=flips, ties=ties,
                end_gain=sum(F(r["gross"]) > 1 for r in group),
                end_reversal=sum((F(r["gross"])-1)*(F(baseline[k]["gross"])-1) < 0 for k, r in now.items()),
                gain_to_loss=sum(F(baseline[k]["gross"]) > 1 > F(r["gross"]) for k, r in now.items()),
                loss_to_gain=sum(F(baseline[k]["gross"]) < 1 < F(r["gross"]) for k, r in now.items()),
                step_outside=sum(r["band"] != "INSIDE" for r in group),
                step_switch=sum(r["band"] != baseline[k]["band"] for k, r in now.items()),
                full_paths=len(complete), full_gain=sum(F(r["gross"]) > 1 for r in complete),
                gain_with_drop=sum(r["gain_with_drop"] for r in complete))


def figure(out, groups, summary, ends):
    """Сколько положительных окон содержат просадку свыше 5%"""
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1240" height="728" viewBox="0 0 1240 728">',
           '<title>Просадки цен внутри окон с положительным итогом, США, 2020 год</title>',
           '<desc>В каждой ячейке показаны число глубоких просадок среди окон с ростом и число таких окон с ростом. Отсутствующие дневные данные исключены</desc>',
           '<rect width="1240" height="728" fill="white"/>',
           '<g font-family="Arial, sans-serif" fill="#162e46">']

    def label(x, y, text, size=17, weight=400, color="#162e46"):
        svg.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" font-weight="{weight}">{text}</text>')

    def bar(x, y, w, h, color):
        if w > 0:
            svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{color}"/>')

    ink, risk, gain = "#44596c", "#a6381a", "#268379"
    label(26, 39, "Рост цены к концу окна и просадка внутри него", 29, 700)
    label(26, 68, "США, 2020 год. На каждом сигнале 16 активных выпусков. Учитываются только полные дневные ряды", 18, color=ink)
    for x, color, text in [(26, risk, "Рост с просадкой свыше 5%"), (340, gain, "Рост с просадкой до 5% включительно")]:
        bar(x, 90, 16, 16, color)
        label(x+25, 104, text)
    label(766, 104, "Справа - выпуски с просадкой свыше 5% из всех выросших", 15, color=ink)
    label(26, 153, "Конец окна", 17, 700)
    for j, caption in enumerate(("Исходные цены", "Режим 0", "Режим 1", "Режим 2")):
        x = 170 + j*265
        label(x, 153, caption, 19, 700)
        for k in (0, 8, 16):
            label(x+k*10-3, 176, k, 14, color=ink)
    rows = index(groups, "signal", "mode")
    for i, (signal, end) in enumerate(ends.items()):
        y = 201+36*i
        if i % 2 == 0:
            bar(16, y-18, 1206, 34, "#eff4f7")
        label(26, y+5, ".".join(reversed(end.split("-"))), 17)
        for j, mode in enumerate(MODES):
            x = 170+265*j
            r = rows[signal, mode]
            a, b = r["gain_with_drop"], r["full_gain"]
            need(0 <= a <= b <= r["full_paths"] <= 16, "plot")
            bar(x, y-8, a*10, 16, risk)
            bar(x+a*10, y-8, (b-a)*10, 16, gain)
            label(x+173, y+5, f"{a} из {b}" if b else "нет роста", 16, color=ink)
    bar(20, 625, 1196, 1, "#bed0da")
    label(26, 657, "Все окна", 18, 700)
    for j, r in enumerate(summary):
        label(170+265*j, 657, f'{r["gain_with_drop"]} из {r["full_gain"]}', 20, 700)
    label(26, 701, "Просадка измерена от предшествующего пика. Периоды одной бумаги считаются отдельно. Выплаты не учтены", 17, color=ink)
    (out / "drawdowns.svg").write_text("\n".join(svg+["</g></svg>", ""]), encoding="utf-8")


def main(out):
    services = {role: module(role) for role in ROLES}
    quotes, active, gaps = inputs(services)
    reference = index(read(OLD / "results/astra/output/relative.csv"), "signal", "mode", "x", "y")
    sessions = defaultdict(list)
    for row in read(LAYOUT / "sessions.csv"):
        sessions[row["signal"]].append(row["date"])
    paths, groups = [], []
    for window_row in read(LAYOUT / "windows.csv"):
        s = window_row["signal"]
        days = [s] + sessions[s]
        need(days[1] == window_row["execution"] and days[-1] == window_row["end"], s)
        ids = sorted((sid for (k, sid), v in active.items() if k == s and v["active"] == "1"),
                     key=lambda sid: int(active[s, sid]["ordinal"]))
        need(len(ids) == 16, s, "count")
        baseline = {}
        for mode in MODES:
            group = [window(services, quotes, mode, days, sid) for sid in ids]
            if mode == "source":
                baseline = {r["security_id"]: r for r in group}
            paths.extend(group)
            groups.append(compare(services, group, baseline, reference))
    need(len(paths) == 768 and len(groups) == 48 and sum(r["pairs"] for r in groups) == len(reference), "scope")
    summary = []
    for mode in MODES:
        items = [r for r in groups if r["mode"] == mode]
        summary.append(dict(mode=mode, **{k: sum(row[k] for row in items) for k in items[0]
                                         if k not in ("signal", "mode")}))
    out.mkdir()
    for name, rows in (("paths", paths), ("gaps", gaps), ("signals", groups), ("summary", summary)):
        save(out, name, rows)
    ends = {r["signal"]: r["end"] for r in paths}
    figure(out, groups, summary, ends)
    print("MATCH price comparisons", len(paths), len(reference), len(gaps), "no portfolio calls")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
