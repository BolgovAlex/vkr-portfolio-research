"""Однопроходная сводка номиналов и проверка раскрытия"""

import csv
from fractions import Fraction as Q
from itertools import combinations
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2])]
from api import compare
from r145 import feed as previous
from r147 import feed

ZERO = Q(0)
EPS = Q("1e-10")
SIGNAL_FIELDS = (
    "book", "day", "end", "ready", "due", "remaining", "a", "clip", "ray", "status", "c", "e", "x",
)
GEOMETRIES = ("full", "cash_only", "equal_positive_targets", "heterogeneous_targets")
FAMILIES = {
    "stock": (
        "ordinary_stock_pct",
        "ray_stock_pct",
        "clip_stock_pct",
        "extra_pp",
        "ray_cut_pp",
        "left_pp",
    ),
    "largest": ("ray_largest_pct", "clip_largest_pct", "largest_drop_pp", "equal_stock_drop_pp"),
    "positions": ("ray_reduced_positions", "clip_reduced_positions", "fewer_reduced_positions"),
}


def least_largest(a, stock):
    """Минимум крупнейшей позиции при фиксированной сумме и заданных потолках"""
    positive = sorted(x for x in a if x > 0)
    if not positive:
        feed.require(stock == 0, "Пустая сумма")
        return ZERO
    prefix = ZERO
    lower_bound = ZERO
    for j, value in enumerate(positive):
        lower_bound = max(lower_bound, (stock - prefix) / (len(positive) - j))
        prefix += value
    feed.require(ZERO <= stock <= prefix, "Сумма вне исходных целей")
    return lower_bound


def measure(row):
    result = compare(row)
    if result["status"] == "STOP":
        return None
    a, ray, clip = row["a"], row["ray"], row["clip"]
    restored_by_positions = sum((x - y for x, y in zip(clip["q"], ray["q"], strict=True)), ZERO)
    feed.require(restored_by_positions == result["extra"], "Расхождение номиналов")
    ray_reduced = sum(q < x for q, x in zip(ray["q"], a, strict=True))
    clip_reduced = sum(q < x for q, x in zip(clip["q"], a, strict=True))
    ordinary = sum(a, ZERO)
    positives = {x for x in a if x > 0}
    equal_stock_drop = ray["high"] - least_largest(a, ray["stock"])
    if result["status"] == "FULL":
        geometry = "full"
    elif ray["stock"] == 0:
        geometry = "cash_only"
    elif len(positives) == 1:
        geometry = "equal_positive_targets"
    else:
        geometry = "heterogeneous_targets"
    strict = geometry == "heterogeneous_targets"
    feed.require(
        equal_stock_drop >= 0
        and (equal_stock_drop > 0) == strict
        and (result["extra"] > 0) == strict
        and 0 <= result["extra"] <= ordinary - ray["stock"]
        and 0 <= clip_reduced <= ray_reduced,
        "Несогласованная геометрия сокращения",
    )
    return dict(
        geometry=geometry,
        heterogeneous=len(positives) > 1,
        ordinary_stock_pct=ordinary,
        ray_stock_pct=ray["stock"],
        clip_stock_pct=clip["stock"],
        extra_pp=result["extra"],
        ray_cut_pp=ordinary - ray["stock"],
        left_pp=result["left"],
        ray_largest_pct=ray["high"],
        clip_largest_pct=clip["high"],
        largest_drop_pp=result["largest_drop"],
        equal_stock_drop_pp=equal_stock_drop,
        ray_reduced_positions=Q(ray_reduced),
        clip_reduced_positions=Q(clip_reduced),
        fewer_reduced_positions=Q(ray_reduced - clip_reduced),
    )


def prior_stock(row):
    """Ориентиры только для проверки опоры публикуемых разностей"""
    target = max(row["due"], row["remaining"])
    refs = (
        previous.protect(row, target, 3, 0)["plan"],
        previous.protect(row, target, 10, 0)["plan"],
        previous.protect(row, Q(3, 4), 3, 0)["plan"],
    )
    return (
        sum(row["x"], ZERO),
        sum(row["a"], ZERO),
        row["ray"]["stock"] if row["ray"] is not None else ZERO,
        *(plan["stock"] if plan is not None else ZERO for plan in refs),
    )


def supported(vector):
    return sum(abs(x) > EPS for x in vector) >= 5


def protected_span(columns):
    """Четыре даты могут затронуть максимум четыре из восьми групп"""
    matrix = np.asarray(columns, dtype=float).T
    norms = np.linalg.norm(matrix, axis=0)
    nonzero = norms > 0
    if not any(nonzero):
        return True
    basis, singular, _ = np.linalg.svd(matrix[:, nonzero] / norms[nonzero], full_matrices=False)
    basis = basis[:, singular > 1e-12]
    blocks = np.array_split(basis, 8)
    for chosen in combinations(blocks, 4):
        sub = np.vstack(chosen)
        if len(sub) < basis.shape[1] or np.linalg.svd(sub, compute_uv=False)[-1] <= 1e-9:
            return False
    return True


def sign_counts(values):
    return dict(
        positive=sum(value > 0 for value in values),
        zero=sum(value == 0 for value in values),
        negative=sum(value < 0 for value in values),
    )


def round_for_output(value):
    return round(float(value), 8)


def summarize(rows):
    scope = feed.scope(rows)
    by_book = {book: [row for row in rows if row["book"] == book] for book in feed.BOOKS}
    active = {book: [row for row in records if row["ready"]] for book, records in by_book.items()}
    for records in by_book.values():
        feed.require(
            [(r["day"], r["end"]) for r in records] == list(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
            and sum(r["ready"] for r in records) == 205,
            "Охват исходных сигналов",
        )
    days = [row["day"] for row in active[feed.BOOKS[0]]]
    refs = [(Q(1),) * len(days)]
    measured = {}
    summary = {}
    for book, records in active.items():
        feed.require([row["day"] for row in records] == days, "Общие активные даты")
        refs.extend(zip(*(prior_stock(row) for row in records), strict=True))
        measured[book] = [measure(row) for row in records]
        common = [m for m in measured[book] if m is not None]
        gain = sign_counts([m["extra_pp"] for m in common])
        summary[book] = dict(
            active_months=len(records),
            compared_months=len(common),
            stop_months=len(records) - len(common),
            strict_gain_months=gain["positive"],
            material_gain_months=sum(m["extra_pp"] > EPS for m in common),
            equal_stock_months=gain["zero"],
            heterogeneous_months=sum(m["heterogeneous"] for m in common),
            geometry={g: sum(m["geometry"] == g for m in common) for g in GEOMETRIES},
            largest_drop_sign=sign_counts([m["largest_drop_pp"] for m in common]),
            fewer_reduced_positions_months=sum(m["fewer_reduced_positions"] > 0 for m in common),
            publication={},
        )
    published = refs.copy()
    for family, fields in FAMILIES.items():
        for book, records in measured.items():
            vectors = {field: tuple(r[field] if r else ZERO for r in records) for field in fields}
            target = summary[book]
            accepted = all(map(supported, vectors.values())) and protected_span([*published, *vectors.values()])
            target["publication"][family] = "OK" if accepted else "UNKNOWN"
            n = target["compared_months"]
            for field, column in vectors.items():
                scale = 1 if family == "positions" else 100
                target[field] = round_for_output(scale * sum(column, ZERO) / n) if accepted else None
            if accepted:
                published.extend(vectors.values())
            if family == "stock":
                target["returned_cut_pct"] = (
                    round_for_output(100 * sum(vectors["extra_pp"], ZERO) / sum(vectors["ray_cut_pp"], ZERO))
                    if accepted else None
                )
    return dict(scope=scope, fee_bp=10, material_threshold_share=str(EPS), books=summary)


def format_table_value(value, digits=3):
    return "UNKNOWN" if value is None else f"{value:.{digits}f}".replace(".", ",")


def section(summary):
    books = summary["books"]
    headings = " | ".join(books)
    bars = " | ".join("---:" for _ in books)

    def row(title, key, digits=3):
        return f"| {title} | " + " | ".join(format_table_value(b[key], digits) for b in books.values()) + " |"

    def counts(title, key):
        return f"| {title} | " + " | ".join(str(b["geometry"][key]) for b in books.values()) + " |"

    def limits(key):
        values = [b[key] for b in books.values()]
        if None in values:
            return None
        return f"от {format_table_value(min(values))} до {format_table_value(max(values))}"

    extra, returned, left = (limits(k) for k in ("extra_pp", "returned_cut_pct", "left_pp"))
    strict = sum(b["strict_gain_months"] for b in books.values())
    material = sum(b["material_gain_months"] for b in books.values())
    full = sum(b["geometry"]["full"] for b in books.values())
    equal = sum(b["equal_stock_months"] for b in books.values())
    largest_down = " | ".join(str(b["largest_drop_sign"]["positive"]) for b in books.values())
    result = [
        "Допустимый объем акций увеличился в среднем "
        f"{extra} п.п. входящего капитала в зависимости от счета. "
        f"Это вернуло {returned}% сокращения пропорционального плана. "
        f"Даже при потолке сохранилось {left} п.п. сокращения"
    ] if extra and returned and left else []

    lines = [
        "# Что дает ограничение крупнейших позиций",
        "",
        "При заданной сумме акций худший месячный шок обнуляет крупнейшую позицию. Сравнение проведено на условных сигналах США из прежних состояний H, B и M. На каждом сигнале используются одинаковые целевые потолки и комиссия 10 б.п. на сторону. Остальные акции могут потерять до 25% в первый месяц. Модель предполагает возможность полного выхода на следующем сигнале",
        "",
        *result,
        "",
        "На счет приходится 270 месячных переходов, включая 205 месяцев с выбором бумаг. Средние и частоты ниже посчитаны на общих допустимых активных сигналах двух способов. Три счета одного месяца используют общую дату",
        "",
        f"| Показатель | {headings} |",
        f"| --- | {bars} |",
        row("Сопоставлено активных сигналов", "compared_months", 0),
        row("Отказы среди активных сигналов", "stop_months", 0),
        row("Исходные вложения после обычных лимитов, %", "ordinary_stock_pct"),
        row("После равномерного сокращения, %", "ray_stock_pct"),
        row("После ограничения крупнейших, %", "clip_stock_pct"),
        row("Прибавка к равномерному сокращению, п.п.", "extra_pp"),
        row("Потеря вложений, сохраняющаяся при потолке, п.п.", "left_pp"),
        row("Возвращенная часть равномерного сокращения, %", "returned_cut_pct"),
        row("Строгий выигрыш по вложениям, месяцев", "strict_gain_months", 0),
        row("Выигрыш больше 10⁻¹⁰ входящего капитала, месяцев", "material_gain_months", 0),
        "",
        f"Из {strict} строгих улучшений {material} превысили содержательный порог. Прибавка проверялась по точным значениям записанных долей. Вложения отнесены к капиталу перед сделкой. Возвращенная часть сокращения равна сумме прибавок, деленной на суммарную потерю вложений при равномерном сокращении на тех же сигналах",
        "",
        f"| Проверка структуры | {headings} |",
        f"| --- | {bars} |",
        row("Сокращено позиций равномерным способом, среднее", "ray_reduced_positions"),
        row("Сокращено позиций при потолке, среднее", "clip_reduced_positions"),
        row("Крупнейшая после равномерного сокращения, %", "ray_largest_pct"),
        row("Крупнейшая после ограничения крупнейших, %", "clip_largest_pct"),
        f"| Крупнейшая позиция уменьшилась, месяцев | {largest_down} |",
        row("Снижение крупнейшей при одинаковой сумме акций, п.п.", "equal_stock_drop_pp"),
        counts("Сохранена вся исходная сумма, месяцев", "full"),
        counts("Допустимы только деньги, месяцев", "cash_only"),
        counts("Сокращение при равных положительных целях, месяцев", "equal_positive_targets"),
        counts("Внутреннее сокращение при неодинаковых целях, месяцев", "heterogeneous_targets"),
        "",
        f"В {full} из {equal} совпадений по сумме обычный план целиком прошел стрессовую проверку. UNKNOWN отмечает величину с недостаточной опорой для публикации по совместной проверке. Направление изменения крупнейшей позиции видно по счетчикам",
        "",
        "Пусть aᵢ - обычные целевые доли, Y - вложение равномерного плана и h - его крупнейшая позиция. При таком h можно разместить до Σ min(aᵢ, h). При Y между нулем и суммой целей равномерный план с неодинаковыми положительными целями оставляет часть этой емкости свободной. Поэтому для того же Y достаточно меньшей крупнейшей позиции. Если все положительные цели равны, оба способа дают одну структуру на любой сумме",
        "",
        "На фиксированной сумме уменьшение крупнейшей позиции на Δ увеличивает уцелевшую стоимость после шока и продажи на 0,75(1 − v)Δ, где v - доля расходов продажи. Рост расходов на перенос между бумагами ограничен величиной (u + v)(n − 1)Δ, где u - расходы покупки и n - число положительных целей. При строгом запасе этой оценки и запасе до обычных лимитов на внутреннем участке появляется возможность увеличить сумму акций. При полностью сохраненном плане прибавка исчерпана исходными целями. На границе нулевого плана оба способа оставляют только деньги",
        "",
        "Вымышленный счет на 100 USD начинает с денег и допускает позиции на 9 и 3 USD. Если после следующей продажи требуется оставить 93,50 USD, равномерное сокращение сохраняет 7,99 USD акциями, крупнейшая позиция составляет 5,99 USD. При той же сумме акций можно оставить 3 USD во второй бумаге и снизить крупнейшую до 4,99 USD. Потолок позволяет использовать этот запас и увеличить вложения до 8,74 USD",
        "",
        "Каждую месячную замену оцениваем отдельно из прежнего состояния счета. Сравнение оценивает номинал в заданной модели защиты. Годовой VaR, независимый рыночный результат и фактическая цена исполнения остаются за пределами опыта",
    ]
    return "\n".join(lines) + "\n"


def write_outputs(output, summary):
    output.mkdir()
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    flat = []
    for book, values in summary["books"].items():
        record = {"book": book}
        for name, value in values.items():
            if isinstance(value, dict):
                record.update({f"{name}_{suffix}": item for suffix, item in value.items()})
            else:
                record[name] = value if value is not None else "UNKNOWN"
        flat.append(record)
    with (output / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(flat[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(flat)


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    feed.require(root.resolve() == HERE.parents[4], "Корень копии")
    rows = tuple({key: row[key] for key in SIGNAL_FIELDS} for row in feed.walk(data))
    write_outputs(output, summarize(rows))
