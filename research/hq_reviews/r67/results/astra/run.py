"""Публикация искусственных примеров, точных границ и свидетельств"""

import csv
import hashlib
import json
import sys
from collections.abc import Iterator
from fractions import Fraction as Q
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

from adapter import CAPITAL, MICRO, analyze

BASE = "55c46ddf45a8c58dd33cad91bcb1a2587fcdd8b1"
MANIFEST = "799a4160ce9f4c9cf1c1bcb521f42bffa3cebed1268c5297a714a561aeba4247"
WEIGHTS = ("1/9", "4/9", "4/9")
LEVEL = "19/20"


def row(name, weight, x, y) -> dict:
    """Фиксированная потеря или интервал потерь в USD переходят в границы NAV"""
    def nav(loss):
        if loss is None:
            return None, None
        small, large = loss if isinstance(loss, tuple) else (loss, loss)
        return (CAPITAL - large) * MICRO, (CAPITAL - small) * MICRO

    xl, xh = nav(x)
    yl, yh = nav(y)
    return dict(scenario=name, weight=weight, x_low=xl, x_high=xh, y_low=yl, y_high=yh)


def examples() -> dict[str, dict]:
    def three(*pairs):
        levels = ["5/9", "22/25", "8/9", "89/100", LEVEL]
        return dict(rows=[row(k, w, *pair)
                          for k, w, pair in zip("ABC", WEIGHTS, pairs, strict=True)],
                    levels=levels)

    cases = {
        "frequency": three((30_000, 30_000), (0, 26_000), (0, 0)),
        "pairing": three((20_000, 0), (0, 30_000), (0, 0)),
        "tie": dict(rows=[row("A", "1/9", 25_000, 10_000),
                          row("B", "4/9", 25_000, 25_000),
                          row("C", "4/9", 10_000, -5_000)],
                    levels=["4/9", "2/3", LEVEL]),
        "bounded": dict(rows=[row("A", "1/20", (9_000, 10_000), (0, 25_000)),
                              row("B", "3/20", (15_000, 35_000), (30_000, 32_000)),
                              row("C", "4/5", -5_000, (-20_000, -2_000))],
                        levels=["4/5", "9/10", LEVEL]),
        "mixed": dict(rows=[row("A", "1/40", None, (5_000, 15_000)),
                            row("B", "1/40", 15_000, None),
                            row("C", "1/20", (10_000, 30_000), 0),
                            row("D", "9/10", 0, 0)], levels=[LEVEL]),
        "both_missing": dict(rows=[row("A", "1", None, None)], levels=[LEVEL]),
        "strict_edge": dict(rows=[row("A", "1/2", None, 75_000),
                                  row("B", "1/2", 90_000, None)], levels=[LEVEL]),
    }
    for w in ("1/40", "1/20", "1/10", "19/20", "39/40"):
        cases["missing_" + w.replace("/", "_")] = dict(
            rows=[row("A", w, None, 0), row("B", str(1 - Q(w)), 0, 0)],
            levels=[LEVEL])
    return cases


def levels() -> Iterator[dict]:
    """Каждая сюръекция на 1, 2 или 3 ранга задает один слабый порядок"""
    weights = dict(zip("ABC", map(Q, WEIGHTS)))
    for n in (1, 2, 3):
        for ranks in product(range(n), repeat=3):
            if len(set(ranks)) != n:
                continue
            groups = [[k for k, r in zip("ABC", ranks) if r == i] for i in range(n)]
            masses = [sum(weights[k] for k in g) for g in groups]
            order = "<".join("=".join(g) for g in groups)
            for i, g in enumerate(groups):
                lower, upper = sum(masses[:i]), sum(masses[:i + 1])
                # ES = (сумма c_j * L_j - alpha * VaR) / (1 - alpha)
                coeff = {k: 0 if rank < i else weights[k] for k, rank in zip("ABC", ranks)}
                coeff[g[0]] += lower
                yield dict(order=order, alpha_left=lower, alpha_right=upper,
                           left_closed=False, right_closed=upper < 1, var="=".join(g),
                           c_A=coeff["A"], c_B=coeff["B"], c_C=coeff["C"],
                           max_mass=masses[-1], var_equals_es=i == n - 1)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(root):
    manifest = HERE / "inputs.sha256"
    if sha(manifest) != MANIFEST:
        raise ValueError("STOP inputs.sha256")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        if sha(root / name) != expected:
            raise ValueError("STOP " + name)


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def save(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8")


def rejected():
    original = examples()["frequency"]["rows"]
    result = []
    for change in ({"scenario": "B"}, {"weight": "1/8"}, {"x_low": None},
                   {"y_low": 0}, {"x_high": 1.0}):
        rows = [original[0] | change, *original[1:]]
        answer = analyze(rows, LEVEL)
        if answer["status"] != "STOP" or answer["rows"]:
            raise AssertionError(change)
        result.append(dict(rows=rows, alpha=LEVEL, result=answer))
    return result


def number(x, places=0):
    return format(Q(x), f",.{places}f").replace(",", " ").replace(".", ",")


def section(data):
    def value(obj, metric, alpha=LEVEL, case="frequency", places=0, edge="lo"):
        return number(data[case, alpha, obj, metric][edge], places)

    def loss_pair(metric, alpha):
        return " / ".join(value(obj, metric, alpha, places=2) for obj in "XY")

    sensitivity = "\n".join(
        f"| {label} | {loss_pair('VAR_USD', a)} | {loss_pair('ES_USD', a)} |"
        for a, label in (("22/25", "88%"), ("8/9", "8/9"), ("89/100", "89%"), (LEVEL, "95%")))
    return f"""## Что показывает риск при трех сценариях

Если на худшую потерю приходится больше 5% вероятности, то при уровне 95% и квантиль потерь (VaR), и средняя потеря в худших 5% случаев (ES) равны максимуму. При весах 1/9, 4/9 и 4/9 даже самый редкий сценарий весит 11,11%. Поэтому совпадение двух показателей неизбежно при любом порядке потерь, в том числе при ничьих

В двух вымышленных примерах каждая политика начинает со 100 000 USD. Потеря равна разности стартового и конечного капиталов. Положительная парная потеря означает, что X закончил с меньшим капиталом, чем Y в том же сценарии

| Сценарий | Вес | Пример 1, X | Пример 1, Y | Пример 2, X | Пример 2, Y | Пример 2, X минус Y |
|---|---:|---:|---:|---:|---:|---:|
| A | 1/9 | 30 000 | 30 000 | 20 000 | 0 | 20 000 |
| B | 4/9 | 0 | 26 000 | 0 | 30 000 | -30 000 |
| C | 4/9 | 0 | 0 | 0 | 0 | 0 |

Все потери в таблице приведены в USD

**Один максимум, разная частота потерь**. В первом примере VaR и ES при 95% составляют {value("X","ES_USD")} USD для обеих политик. Но Y дополнительно теряет 26 000 USD в сценарии B. Вероятность потерять строго больше 10 000 USD составляет 1/9 у X и 5/9 у Y. Для порога 25 000 USD получаются те же частоты. Средний логарифмический рост, взвешенный по сценариям, равен {value("X","MEAN_LOG_BP",places=2)} и {value("Y","MEAN_LOG_BP",places=2)} базисного пункта соответственно. Весь разрыв в {value("X_MINUS_Y","MEAN_LOG_BP",places=2)} базисного пункта дает вес 4/9 при отношении конечных капиталов 100 000 к 74 000

Ближайшая к 95% точка скачка VaR в этом примере равна 8/9. Ровно здесь хвост целиком занят сценарием A, а накопленная вероятность остальных сценариев уже достигает уровня квантиля. Поэтому VaR различает политики, хотя ES еще одинаков. При 88% хвост шире. После сценария A в него попадает еще 2/225 вероятности из следующего по тяжести исхода

| Уровень | VaR, X / Y, USD | ES, X / Y, USD |
|---|---:|---:|
{sensitivity}

![Скачок квантиля и непрерывное изменение средней хвостовой потери](figure.svg)

**Риск отдельного счета и риск отстать от другого счета**. Во втором примере при 95% разность ES двух счетов составляет {value("X_MINUS_Y","ES_USD",case="pairing")} USD в пользу X. Максимумы приходятся на разные сценарии. В сценарии A политика X проигрывает Y {value("PAIRED","ES_USD",case="pairing")} USD. Этот сценарий один покрывает весь хвост парных потерь. Поэтому ES парного проигрыша положителен, хотя у X меньше собственная хвостовая потеря

**Если часть исходов неизвестна**. Пусть в 95% случаев конечный капитал равен начальному, а для остальных 5% известно только, что он положителен. VaR при 95% равен нулю, но ES может принять любое значение от нуля до {value("X","ES_USD",case="missing_1_20",edge="hi")} USD, исключая верхнюю границу. Если неизвестны лишь 2,5%, верхняя граница снижается до {value("X","ES_USD",case="missing_1_40",edge="hi")} USD и тоже не достигается. Средний логарифмический рост в обоих случаях не ограничен ни сверху, ни снизу

При таких весах рядом с VaR и ES на уровне 95% стоит приводить все потери по общим сценариям, их веса и массу неизвестных исходов. Два совпадающих числа дают одно свидетельство о максимуме. Эти выводы относятся к заданному распределению. Частоты в примерах заданы условиями задачи и не оценивают рыночную вероятность убытка или годовой риск конкретной стратегии
"""


def figure():
    # Только отрисовка известных формул, узлы не участвуют в расчете границ
    x_color, y_color, same = "#006c84", "#b74713", "#352a50"
    outer, ink = "#dde4ed", "#17283c"
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1180" height="752" viewBox="0 0 1180 752">',
           '<title>Потери в первом примере при разных уровнях риска</title>',
           '<desc>При уровне 8/9 квантиль еще различается, ES уже равен 30 тысячам USD у обеих политик</desc>',
           '<rect width="1180" height="752" fill="white"/>',
           '<g font-family="DejaVu Sans, Arial, sans-serif">']

    def label(x, y, text, size=20, anchor="start", bold=400, color=ink):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{bold}" '
                   f'font-size="{size}" fill="{color}">{text}</text>')

    def line(points, color=outer, width=2):
        pairs = " ".join(f"{u:.3f},{v:.3f}" for u, v in points)
        svg.append(f'<polyline points="{pairs}" stroke="{color}" stroke-width="{width}" fill="none"/>')

    label(44, 54, "Когда оба показателя сводятся к одной потере", 34, bold=700)
    label(44, 96, "Пример 1, стартовый капитал 100 000 USD, потери в тысячах USD", 22)
    for x, name, color in [(46, "X", x_color), (159, "Y", y_color), (270, "X и Y совпадают", same)]:
        line([(x, 142), (x + 42, 142)], color, 5)
        label(x + 54, 149, name, 21)
    for left, floor, title in [(98, 0, "VaR, квантиль потерь"), (665, 15, "ES, средняя потеря в хвосте")]:
        def px(level):
            return left + 450 * (level - Q(4, 5)) / Q(3, 20)

        def py(loss):
            return 549 - 300 * (loss - floor) / (30 - floor)

        label(left, 205, title, 23, bold=700)
        edge = px(Q(8, 9))
        svg.append(f'<rect x="{edge:.3f}" y="236" width="{left+450-edge:.3f}" height="313" fill="#f3f1fa"/>')
        for loss in ([0, 10, 20, 26, 30] if not floor else [15, 20, 25, 30]):
            line([(left, py(loss)), (left + 450, py(loss))])
            label(left - 14, py(loss) + 7, loss, 18, "end")
        for a, mark in [(Q(4, 5), "80%"), (Q(17, 20), "85%"), (Q(8, 9), "8/9"), (Q(19, 20), "95%")]:
            line([(px(a), 238), (px(a), 549)], "#9a98b2" if a == Q(8, 9) else outer, 1)
            label(f"{px(a):.3f}", 586, mark, 19, "middle")
        label(left + 225, 623, "Уровень вероятности", 19, "middle")
        line([(edge, 249), (left + 450, 249)], same, 5)
        for loss, color in [(0, x_color), (26, y_color)]:
            if not floor:
                line([(left, py(loss)), (edge, py(loss))], color, 5)
                svg.append(f'<circle cx="{edge:.3f}" cy="{py(loss)}" r="6" fill="{color}"/>')
            else:
                points = []
                for i in range(121):
                    a = Q(4, 5) + Q(i, 120) * (Q(8, 9) - Q(4, 5))
                    es = loss + Q(30 - loss, 9) / (1 - a)
                    points.append((px(a), py(es)))
                line(points, color, 5)
        color = same if floor else "white"
        svg.append(f'<circle cx="{edge:.3f}" cy="249" r="6" fill="{color}" stroke="{same}" stroke-width="3"/>')
    label(44, 680, "При 8/9 закрашенная точка входит в график, пустая исключена", 21, bold=700)
    label(44, 718, "Правее 8/9 обе меры у обеих политик равны 30 000 USD. Вертикальные шкалы различаются", 19)
    return "\n".join(svg + ["</g>", "</svg>", ""])


def main(root, out):
    verify(root)
    cases = examples()
    data, rows, details, profiles, masses = {}, [], [], [], []
    for case, spec in cases.items():
        for alpha in spec["levels"]:
            answer = analyze(spec["rows"], alpha)
            if answer["status"] != "OK":
                raise ValueError((case, alpha, answer["issues"]))
            head = dict(scenario_set=case, alpha=alpha)
            for record in answer["rows"]:
                data[case, alpha, record["object"], record["metric"]] = record
                rows.append(head | record)
            details.extend(head | r for r in answer["details"])
            profiles.append(head | answer["profiles"])
            if alpha == spec["levels"][0]:
                for obj, mass in answer["mass"].items():
                    masses.append(dict(scenario_set=case, object=obj) | mass)
    regions = list(levels())
    errors = rejected()
    out.mkdir(parents=True, exist_ok=False)
    save(out / "inputs.json", cases)
    save(out / "witnesses.json", profiles)
    save(out / "stops.json", errors)
    table(out / "examples.csv", rows)
    table(out / "status.csv", details)
    table(out / "mass.csv", masses)
    table(out / "levels.csv", regions)
    (out / "section.md").write_text(section(data), encoding="utf-8")
    (out / "figure.svg").write_text(figure(), encoding="utf-8")
    save(out / "summary.json", dict(
        base=BASE, manifest_sha256=MANIFEST, version="1.0", scope="SYNTHETIC_ONLY",
        market_permission="NOT_GRANTED", market_paths="NOT_RUN", annual_risk="UNKNOWN",
        M04="STOP", scenario_sets=len(cases), evaluations=len(profiles),
        weak_orders=len({r["order"] for r in regions}), regions=len(regions),
        bounds_OK=len(rows), exact_UNKNOWN=sum(r["exact_status"] == "UNKNOWN" for r in details),
        rejected_STOP=len(errors), absolute_log_error_bp="1e-22",
        nearest_break="8/9", example_2_es_gap_usd=data["pairing", LEVEL, "X_MINUS_Y", "ES_USD"]["lo"],
        example_2_paired_es_usd=data["pairing", LEVEL, "PAIRED", "ES_USD"]["lo"]))
    lines = [sha(f) + "  " + f.name + "\n" for f in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
