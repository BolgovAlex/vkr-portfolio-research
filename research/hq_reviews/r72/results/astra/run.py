"""Статическая арифметика цен R72. Библиотека CPython 3.13"""

import csv
import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from functools import lru_cache
from itertools import combinations
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from adapter import process
import report

BASE = "c2162facf06821a7fe9de02d1195776b2c275dd9"
INPUT_SHA = "5a0ddccfa85d655b8267bdcb13daebda88ff15cc979755f1303802b23614a95f"
PREFIX = Path("research/hq_reviews/r72")
MODES = ("source", "m0", "m1", "m2")
FIELDS = ("x0", "x1", "y0", "y1")
STEP = 10**8


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(root):
    manifest = HERE / "inputs.sha256"
    require(digest(manifest) == INPUT_SHA, "изменена опись Astra")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        sha, filename = line.split("  ")
        require(digest(root / filename) == sha, "конфликт SHA-256 " + filename)
    return root / PREFIX


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def load(src):
    layout = src.parent / "r71/layout"
    windows = read(layout / "windows.csv")
    members = read(layout / "universe.csv")
    sessions = read(layout / "sessions.csv")
    require(len(windows) == 12 and len(sessions) == 252, "размер календаря")
    anchor = "2019-12-31"
    dates, active = [anchor], {}
    for w in windows:
        s = w["signal"]
        days = [row["date"] for row in sessions if row["signal"] == s]
        require(s == dates[-1] and len(days) == int(w["sessions"]) and
                days[0] == w["execution"] and days[-1] == w["end"], "границы окна")
        dates.extend(days)
        group = [r for r in members if r["signal"] == s and r["active"] == "1"]
        group.sort(key=lambda r: int(r["ordinal"]))
        ids = [r["security_id"] for r in group]
        require([int(r["ordinal"]) for r in group] == list(range(1, 17)) and
                len(set(ids)) == int(w["active"]) == 16, "активный состав")
        active[s] = ids
    require(dates == sorted(set(dates)) and dates[-1] == "2020-12-30" and len(dates) == 253,
            "календарь сессий")
    scales = read(src.parent / "r71/factors/scale.csv")
    require(len(scales) == 759, "длина шкалы")
    for j in range(3):
        part = [r for r in scales if r["regime"] == str(j)]
        require([r["date"] for r in part] == dates and
                all(int(r["t"]) == i for i, r in enumerate(part)), "порядок шкалы")
    prices = read(src / "prices/prices.csv")
    return windows, active, prices, scales


def scale_map(rows):
    by_key = {}
    for row in rows:
        key = (row["date"], "m" + row["regime"])
        value = Q(row["scale"])
        require(value > 0 and key not in by_key, "коэффициент или повтор даты")
        by_key[key] = value
        by_key[row["date"], "source"] = Q(1)
    return by_key


def project(prices, scales, active):
    """Только обычные цены активных выпусков. Статус привязан к своей фазе"""
    data, counts = {}, Counter()
    for r in prices:
        phase, signal, d, code = (r[k] for k in ("phase", "signal", "date", "security_id"))
        if phase not in ("signal", "close"):
            continue
        key = (phase, signal, d, code)
        counts[phase, r["status"]] += 1
        if code not in active[signal]:
            continue
        require(key not in data, "повтор цены")
        raw = [r[m + "_cents"] for m in MODES]
        if r["status"] == "UNKNOWN":
            require(all(x == "" for x in raw), "подмена UNKNOWN")
            data[key] = (None,) * 4
            counts[phase, "active_unknown"] += 1
        else:
            require(r["status"] == "OK" and all(c.isascii() and c.isdigit() for c in raw),
                    "нет допустимого основания или целого числа центов")
            values = tuple(map(int, raw))
            require(min(values) > 0 and all(round(values[0]*scales[d, m]) == v
                    for m, v in zip(MODES, values)), "подмена шкалы или цены")
            data[key] = values
    return data, counts


def request(prices):
    return {"op": "relative", **dict(zip(FIELDS, prices, strict=True))}


def response(prices):
    answer = process(request(prices))
    require(answer["status"] != "STOP", answer.get("reason", ""))
    return answer


def ratio(values):
    x0, x1, y0, y1 = values
    return Q(x1*y0, x0*y1)


def box(prices, s0, s1):
    """Внешние границы отношения по четырем точным неокругленным ценам"""
    smooth = tuple(p*s for p, s in zip(prices, (s0, s1, s0, s1)))
    require(min(smooth) > Q(1, 2), "есть цена, округляемая в ноль")
    radii = [Q(0) if p.denominator == 1 else Q(1, 2) for p in smooth]
    # Знаки производных по x0, x1, y0, y1
    direction = (-1, 1, 1, -1)
    return tuple(ratio([p + side*k*r for p, k, r in zip(smooth, direction, radii)])
                 for side in (-1, 1))


def classify(before, after):
    if before * after < 0:
        return "INVERSION"
    if before == 0:
        return "TIE" if after == 0 else "TIE_BROKEN"
    return "TIE_CREATED" if after == 0 else "STABLE"


def compare(before, after, s0, s1) -> dict:
    src, dst = response(before), response(after)
    require(src["status"] == dst["status"], "различная доступность цен")
    if src["status"] == "UNKNOWN":
        return {"status": "UNKNOWN", "outcome": "UNKNOWN"}
    require(all(round(p*s) == q for p, s, q in zip(before, (s0, s1, s0, s1), after)),
            "несогласованное округление")
    r, z = Q(src["ratio"]), Q(dst["ratio"])
    low, high = box(before, s0, s1)
    require(low <= z <= high and low <= r <= high, "нарушена граница квантования")
    a, b = src["sign"], dst["sign"]
    candidate = (a == 1 and low < 1) or (a == -1 and high > 1)
    return dict(status="OK", outcome=classify(a, b), source_ratio=r, ratio=z,
                source_sign=a, sign=b, residual=z/r, bound_lo=low/r, bound_hi=high/r,
                inversion_candidate=int(candidate))


def endpoints(data, w, code):
    s = w["signal"]
    return data["signal", s, s, code], data["close", s, w["end"], code]


def cases(windows, active, data, scales):
    for w in windows:
        s, e = w["signal"], w["end"]
        for x, y in combinations(active[s], 2):
            rows = (*endpoints(data, w, x), *endpoints(data, w, y))
            original = tuple(r[0] for r in rows)
            for i, mode in enumerate(MODES):
                selected = tuple(r[i] for r in rows)
                result = compare(original, selected, scales[s, mode], scales[e, mode])
                yield dict(signal=s, end=e, mode=mode, x=x, y=y, **result)


@lru_cache(maxsize=16384)
def logarithm(n):
    """Центр и внешние границы ln(n) через соседние значения Decimal"""
    with localcontext() as ctx:
        ctx.prec = 48
        y = Decimal(n).ln()
        return Q(y), Q(y.next_minus()) if n != 1 else Q(0), Q(y.next_plus()) if n != 1 else Q(0)


def bp(x, direction=0):
    """10 000 ln(x), границы округлены наружу с шагом 10^-8 б.п."""
    a, left, right = logarithm(x.numerator)
    b, bottom, top = logarithm(x.denominator)
    if direction == 0:
        return format(10_000*(a-b), ".8f")
    if direction < 0:
        ticks = (10_000 * STEP * (left - top)) // 1
    else:
        ticks = -((10_000 * STEP * (bottom - right)) // 1)
    return format(Q(ticks, STEP), ".8f")


def extreme(row):
    x = row["residual"]
    return max(x, 1/x)


def detail(row):
    result = {k: row.get(k) for k in ("signal", "end", "mode", "x", "y", "status", "outcome",
                                        "source_ratio", "ratio", "source_sign", "sign", "inversion_candidate")}
    fields = ("source_log_bp", "log_bp", "delta_bp", "abs_delta_bp", "lo_bp", "hi_bp")
    result.update(dict.fromkeys(fields))
    if row["status"] == "OK":
        result.update(source_log_bp=bp(row["source_ratio"]), log_bp=bp(row["ratio"]),
                      delta_bp=bp(row["residual"]), abs_delta_bp=bp(extreme(row)),
                      lo_bp=bp(row["bound_lo"], -1), hi_bp=bp(row["bound_hi"], 1))
    return result


def ranks(windows, data, active):
    """Место по убыванию множителя цены среди доступных выпусков окна"""
    out = []
    for w in windows:
        s = w["signal"]
        roster = {code: dict(signal=s, end=w["end"], security_id=code) for code in active[s]}
        for i, mode in enumerate(MODES):
            rates = {}
            for code in roster:
                first, last = endpoints(data, w, code)
                if first[i] is not None and last[i] is not None:
                    rates[code] = Q(last[i], first[i])
            for code, row in roster.items():
                row["known"] = len(rates)
                row[mode] = (1 + sum(r > rates[code] for r in rates.values())
                             if code in rates else None)
        out.extend(roster.values())
    return out


def aggregate(rows, windows):
    output = []
    for window in [*windows, None]:
        for mode in MODES:
            group = [r for r in rows if r["mode"] == mode and
                     (window is None or r["signal"] == window["signal"])]
            valid = [r for r in group if r["status"] == "OK"]
            counts = Counter(r["outcome"] for r in group)
            worst = max(valid, key=extreme) if valid else {}
            output.append(dict(
                signal=window["signal"] if window else "ALL",
                end=window["end"] if window else "ALL", mode=mode,
                pairs=len(group), known=len(valid), unknown=counts["UNKNOWN"],
                source_ties=counts["TIE"]+counts["TIE_BROKEN"],
                ties=counts["TIE"]+counts["TIE_CREATED"],
                ties_created=counts["TIE_CREATED"], ties_broken=counts["TIE_BROKEN"],
                stable_strict=counts["STABLE"], candidates=sum(r["inversion_candidate"] for r in valid),
                inversions=counts["INVERSION"],
                inversion_rate=Q(counts["INVERSION"], len(valid)) if valid else None,
                max_abs_bp=bp(extreme(worst)) if worst else None, max_signal=worst.get("signal"),
                max_before_bp=bp(worst["source_ratio"]) if worst else None,
                max_after_bp=bp(worst["ratio"]) if worst else None,
                max_x=worst.get("x"), max_y=worst.get("y")))
    return output


def coverage(windows, data, active, raw):
    counts = Counter((r["signal"], r["phase"]) for r in raw if r["status"] == "UNKNOWN")
    output = []
    for w in windows:
        s = w["signal"]
        unavailable = [k for k, values in data.items() if k[1] == s and values[0] is None]
        complete = sum(all(p[0] is not None for p in endpoints(data, w, code))
                       for code in active[s])
        output.append(dict(signal=s, end=w["end"], active=len(active[s]),
                           unknown_signal=counts[s, "signal"], unknown_close=counts[s, "close"],
                           unknown_active_marks=sum(k[0] == "signal" for k in unavailable),
                           unknown_active_closes=sum(k[0] == "close" for k in unavailable),
                           unknown_active_end=sum(k[2] == w["end"] for k in unavailable),
                           complete_endpoints=complete, usable_pairs=complete*(complete-1)//2))
    return output


def prefixes(windows, active, prices, scale_rows, full):
    """Только проверки информации к началу, первому и последнему закрытиям двух окон"""
    results = []
    for w in windows[:2]:
        signal = w["signal"]
        for through in (signal, w["execution"], w["end"]):
            part = [r for r in prices if r["signal"] == signal and r["date"] <= through
                    and r["phase"] in ("close", "signal")]
            scales = scale_map([r for r in scale_rows if r["date"] <= through])
            cut, _ = project(part, scales, {signal: active[signal]})
            require(cut == {k: v for k, v in full.items() if k[1] == signal and k[2] <= through},
                    "несовпадение цен префикса")
            for i, mode in enumerate(MODES):
                def available(code):
                    start = cut["signal", signal, signal, code][i]
                    last = cut.get(("close", signal, w["end"], code))
                    return start, None if last is None else last[i]

                statuses = Counter(response((*available(x), *available(y)))["status"]
                                   for x, y in combinations(active[signal], 2))
                require(through == w["end"] or statuses["OK"] == 0, "преждевременная оценка")
                results.append(dict(signal=signal, through=through, mode=mode, price_rows=len(cut),
                                    matched_prefix=1, complete_pairs=statuses["OK"],
                                    unknown_pairs=statuses["UNKNOWN"]))
    return results


def synthetic():
    # Нормированные величины на единицу вымышленного исходного капитала
    start, end = Q(1), Q(3, 4)
    examples = []
    for kind, fx, fy, cash, right in (
        ("FULL", Q(110, 100), Q(108, 100), Q(0), Q(0)),
        ("CASH", Q(110, 100), Q(108, 100), Q(1, 2), Q(0)),
        ("RIGHT", Q(110, 100), Q(105, 100), Q(0), Q(4, 100)),
    ):
        def factors(a, b):
            return b*fx/a, (b*(1-cash)*fy + cash + right)/(a*(1-cash) + cash)

        x, y = factors(Q(1), Q(1))
        xx, yy = factors(start, end)
        examples.append(dict(source="SYNTHETIC_ONLY", case=kind, s0=start, s1=end,
                             price_x=fx, price_y=fy, cash_y=cash, right_y=right,
                             x=x, y=y, scaled_x=xx, scaled_y=yy, ratio=x/y, scaled_ratio=xx/yy,
                             inversion=int((x-y)*(xx-yy) < 0)))
    return examples


def examples():
    # Две вымышленные даты. Последняя цена Y попадает ровно на половину цента
    initial = (100, 102, 101, 103)
    s0, s1 = Q(1), Q(1, 2)
    selected = tuple(round(c*s) for c, s in zip(initial, (s0, s1, s0, s1)))
    out = []
    for values in (selected, initial, (100, None, 101, 103), (100, 102, 101, 0)):
        query = request(values)
        out.append(dict(source="SYNTHETIC_ONLY", request=query, response=process(query)))
    out[0].update(s0=str(s0), s1=str(s1), original=out[1],
                  outcome=compare(initial, selected, s0, s1)["outcome"])
    return out[0], out[2:]


def write(path, text):
    path.write_text(text.rstrip() + "\n", encoding="utf-8", newline="\n")


def document(path, data):
    write(path, json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2))


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(root, out):
    src = inputs(root)
    windows, active, prices, raw_scales = load(src)
    scales = scale_map(raw_scales)
    data, counts = project(prices, scales, active)
    checks = prefixes(windows, active, prices, raw_scales, data)
    gaps = coverage(windows, data, active, prices)
    rows = list(cases(windows, active, data, scales))
    stats = aggregate(rows, windows)
    details = [detail(r) for r in rows]
    rank_rows = ranks(windows, data, active)
    places = {(r["signal"], r["security_id"]): r for r in rank_rows}
    screens = []
    for item, r in zip(details, rows):
        if not item["inversion_candidate"]:
            continue
        screen = dict(item, relative_lower=r["bound_lo"], relative_upper=r["bound_hi"])
        for side in ("x", "y"):
            rank = places[r["signal"], r[side]]
            screen[side+"_rank_source"] = rank["source"]
            screen[side+"_rank_new"] = rank[r["mode"]]
        screens.append(screen)
    baskets = synthetic()
    example, exceptions = examples()
    summary = dict(base=BASE, role="astra", experiment="US_2020_M04_PRICES_01",
                   input_manifest_sha256=INPUT_SHA, windows=len(windows), transitions=sum(
                       int(w["sessions"]) for w in windows), pairs_per_scale=len(rows)//len(MODES),
                   raw_unknown_signal=counts["signal", "UNKNOWN"],
                   raw_unknown_close=counts["close", "UNKNOWN"],
                   unknown_active_close=counts["close", "active_unknown"],
                   screen_candidates=len(screens), strict_inversions=sum(
                       r["outcome"] == "INVERSION" for r in details),
                   status="OK", scope="PRICE_ARITHMETIC_ONLY", prefix_checks=len(checks),
                   unknown={"status": "UNKNOWN", "reason": "пропуски цен и доступность редакции индекса на дату"},
                   accounts={"status": "STOP", "reason": "NOT_GRANTED, допуск ограничен арифметикой цен"})
    out.mkdir(parents=True, exist_ok=False)
    for name, records in (("relative", details), ("windows", stats), ("ranks", rank_rows), ("coverage", gaps),
                          ("prefixes", checks), ("candidates", screens), ("synthetic", baskets)):
        table(out / (name+".csv"), records)
    for name, data_out in (("example", example), ("exceptions", exceptions), ("summary", summary)):
        document(out / (name+".json"), data_out)
    write(out / "figure.svg", report.figure(stats, screens))
    write(out / "section.md", report.section(stats, screens, gaps, baskets, example, summary))
    write(out / "sha256.txt", "\n".join(f"{digest(p)}  {p.name}" for p in sorted(out.iterdir())))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
