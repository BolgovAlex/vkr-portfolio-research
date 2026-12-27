"""Повтор условных исходов, границ и материала для главы"""

import csv
import hashlib
import json
import sys
from decimal import Decimal, localcontext
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
REVISION = "918ff1488794dd33da5899abb066a48a476706de"
OBS = "research/hq_reviews/r66/observations"
FORECASTS = "research/hq_reviews/r25/results/astra/forecasts.csv"
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря")


def load_adapter():
    spec = spec_from_file_location("r66_sol_3_adapter", HERE / "adapter.py")
    implementation = module_from_spec(spec)
    spec.loader.exec_module(implementation)
    return implementation


cash = load_adapter()


def pins(root):
    manifest = HERE / "inputs.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        path = root / relative
        cash.need(path.is_file() and not path.is_symlink(), relative, "MISSING_PINNED_FILE")
        cash.need(hashlib.sha256(path.read_bytes()).hexdigest() == digest, relative, "PINNED_HASH_MISMATCH")
    return hashlib.sha256(manifest.read_bytes()).hexdigest()


def write_table(out, name, rows):
    if not rows:
        return
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as dest:
        writer = csv.DictWriter(dest, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def decimal(value):
    ratio = Fraction(value)
    with localcontext() as ctx:
        ctx.prec = 40
        return Decimal(ratio.numerator) / Decimal(ratio.denominator)


def pretty(value, places=2):
    if value == cash.U:
        return value
    return f"{decimal(value):.{places}f}".replace(".", ",")


def dmy(value):
    return f"{int(value[8:])}.{value[5:7]}"


def day_month(value):
    return f"{int(value[8:])} {MONTHS[int(value[5:7])-1]}"


def chapter(result):
    tables = result["tables"]
    weights = {r["estimate"]: r for r in tables["sample_weights"]}
    bounds = weights["FULL_TIGHT"]
    levels = tables["comparison_means"][0]
    totals = result["summary"]
    flip = next(r for r in tables["comparison_by_signal"] if r["price_to_gross"] == "FLIP")
    example = max((r for r in tables["outcomes"] if r["status"] == "CONDITIONAL"),
                  key=lambda r: abs(Fraction(r["gross_delta_bp"]) - Fraction(r["price_delta_bp"])))
    example_right = next(r for r in tables["right_timing"] if
                         (r["signal"], r["security_id"]) == (example["signal"], example["security_id"])
                         and r["payment_timing"] == "AFTER_EXIT")
    entry_case = next(r for r in tables["right_timing"] if r["boundary"] == "ENTRY")
    exit_cases = [r for r in tables["right_timing"] if r["boundary"] == "EXIT"]
    witnesses = []
    for row in result["rows"]:
        if row["status"] != cash.U:
            continue
        candidates = [r for r in tables["extrema"] if (r["signal"], r["security_id"], r["regime"]) ==
                      (row["signal"], row["security_id"], "TIGHT")]
        lo, hi = (next(r["candidate_y"] for r in candidates if r[field]) for field in ("min_witness", "max_witness"))
        when = next(r["date"] for r in tables["gaps"] if (r["signal"], r["security_id"]) ==
                    (row["signal"], row["security_id"]))
        witnesses.append(f"| {row['security_id']} | {dmy(when)} | {pretty(row['known_usd'])} | "
                         f"{pretty(Fraction(row['sharp_lower_y']) * 100, 4)} | {pretty(row['tight_lo_bp'], 4)} … "
                         f"{pretty(row['tight_hi_bp'], 4)} | {pretty(Fraction(lo) * 100, 4)} / {pretty(Fraction(hi) * 100, 4)} |\n")
    return f"""# Как дивидендные права влияют на сравнение прогнозов

На 11 закрытых интервалах с января по декабрь 2020 года сравниваются прогнозы бустинга B и исторического распределения H на одних и тех же выпусках. Из 176 пар условный валовой исход известен у 174. В первичной сводке доступные выпуски имеют равные веса внутри даты, затем даты усредняются поровну. Отрицательная разность B−H означает меньшую потерю у B. Единица измерения - базисный пункт шкалы доходности

| Исход | Средняя парная потеря B−H, б.п. |
| --- | ---: |
| Только изменение цены | {pretty(levels['price_bp'], 4)} |
| Изменение цены и права по дате ex | {pretty(levels['gross_bp'], 4)} |
| Те же права с признанием в день плановой выплаты | {pretty(levels['plan_bp'], 4)} |

По квантилям 5%, 50% и 95% разности по валовому исходу составляют {pretty(levels['d05_bp'], 4)}, {pretty(levels['d50_bp'], 4)} и {pretty(levels['d95_bp'], 4)} б.п. без деления на три. Средняя потеря ниже у B, а на квантиле 5% ниже у H

## Граница права и плановый срок

Цена на общем закрытии совпала у всех {totals['shared_price_points']} пар соседних входов и выходов с тем же выпуском. В расчет входят права после закрытия входа и до закрытия выхода включительно. Начисление {pretty(entry_case['rate_usd'])} USD по {entry_case['security_id']} в дату входа {day_month(entry_case['date'])} исключается. Два события точно в дату выхода, на {pretty(exit_cases[0]['rate_usd'], 4)} и {pretty(exit_cases[1]['rate_usd'])} USD на акцию, учитываются. У {totals['temporal_counts']['AFTER_EXIT']} прав плановая оплата назначена после выхода. У двух событий срок неизвестен. Перевод требования в деньги сам по себе повторного дохода не дает

Включение прав меняет разность потерь у {totals['rights_score_changes']} пар, переход к плановой выплате - у {totals['plan_score_changes']}. Знаки по отдельным парам сохраняются. На интервале от {day_month(flip['entry'])} до {day_month(flip['exit'])} среднее от +{pretty(flip['price_bp'], 4)} б.п. по цене переходит к {pretty(flip['gross_bp'], 4)} б.п. при учете прав. Если перенести признание тех же прав на плановую выплату, разность на этом интервале снова становится положительной, +{pretty(flip['plan_bp'], 4)} б.п. На всей выборке знак сохраняется при обоих изменениях

Для {example['security_id']} цена входа составляет {pretty(example['entry_usd'])} USD, цена выхода {pretty(example['exit_usd'])} USD. Право на {pretty(example_right['rate_usd'])} USD возникло {day_month(example_right['date'])}. Плановая выплата {day_month(example_right['scheduled'])} следует после выхода {day_month(example['exit'])}. Учет права повышает доходность на {pretty(example['rights_uplift_bp'], 4)} б.п. и уменьшает разность потерь с {pretty(example['price_delta_bp'], 4)} до {pretty(example['gross_delta_bp'], 4)} б.п. При признании по плановому сроку этот эффект исчезает на данном интервале

![Разность потерь при разных правилах учета и при полном знаменателе](figure.svg)

## Что допускают два пропуска

| Выпуск | Дата пропуска | Известная стоимость выхода с известными правами, USD | Нижняя доходность, % | Границы B−H, б.п. | Доходности свидетелей минимума и максимума, % |
| --- | --- | ---: | ---: | ---: | ---: |
{''.join(witnesses)}
У обеих строк отсутствует допустимая промежуточная цена на дату с неподтвержденными условиями денежного события. Концы интервалов известны. При сопоставимой базе и неотрицательной неизвестной ставке нижняя граница доходности равна отношению известной стоимости выхода к цене входа минус единица. Это ограничение сильнее общего Y ≥ −1. Фактические суммы и сроки выплат остаются неизвестными

Разность квантильных потерь при одном общем Y для обеих моделей непрерывна и линейна между их квантилями. После последнего квантиля наклоны обеих потерь совпадают, поэтому разность постоянна. Достаточно проверить нижнюю границу и все квантили выше нее. Показанные свидетели лежат в уточненной области, поэтому уточнение не меняет ни одного экстремума. Оба пропуска относятся к разным выпускам и датам, их отдельные свидетели совместимы в рамках этих предположений

Если поровну взвесить 174 известных ключа, средняя разность равна {pretty(weights['KNOWN_EQUAL_KEYS']['lo_bp'], 6)} б.п. При исходных весах 1/176 вклад известных ключей равен {pretty(weights['KNOWN_SUBTOTAL_AT_1_OVER_176']['lo_bp'], 6)} б.п. Это частичная сумма. После добавления точных границ двух неизвестных полная разность лежит между {pretty(bounds['lo_bp'], 6)} и {pretty(bounds['hi_bp'], 6)} б.п. При обоих правилах учета прав вывод относится к этой условной выборке разработки. Последние 16 ключей без следующего закрытия остаются вне проверки
"""


def draw(result, out):
    metrics = result["tables"]["comparison_means"][0]
    full = next(r for r in result["tables"]["sample_weights"] if r["estimate"] == "FULL_TIGHT")
    flip = next(r for r in result["tables"]["comparison_by_signal"] if r["price_to_gross"] == "FLIP")
    groups = [
        (105, "11 интервалов", [metrics["price_bp"], metrics["gross_bp"], metrics["plan_bp"]]),
        (233, f"{day_month(flip['entry'])} - {day_month(flip['exit'])}", [flip["price_bp"], flip["gross_bp"], flip["plan_bp"]]),
    ]
    graphic = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox="0 0 920 422",
                         attrib={"role": "img", "aria-labelledby": "title desc", "font-family": "system-ui, sans-serif"})
    ET.SubElement(graphic, "title", id="title").text = "Разность квантильных потерь B минус H"
    ET.SubElement(graphic, "desc", id="desc").text = (
        "В среднем все варианты отрицательны. На интервале с 3 февраля по 2 марта знак меняется при учете начисленных прав."
    )

    def add(tag, **attributes):
        return ET.SubElement(graphic, tag, {key.replace("_", "-"): str(val) for key, val in attributes.items()})

    def label(x, y, value, size=17, weight=400):
        add("text", x=x, y=y, font_size=size, font_weight=weight, fill="#192c40").text = value

    def x_pos(value):
        return 298 + int((decimal(value) + 8) * 495 / 12)

    colors = ("#54778d", "#11765f", "#a14b30")
    phrases = ("Только цена", "По дате права", "По плановой выплате")
    add("rect", width=920, height=422, fill="#ffffff")
    label(30, 39, "Что меняется при учете дивидендных прав", 25, 700)
    label(30, 68, "Разность потерь B−H, базисные пункты доходности", 17)
    for tick in range(-8, 5, 2):
        x = x_pos(tick)
        add("line", x1=x, x2=x, y1=102, y2=361, stroke="#667b8d" if tick == 0 else "#dce4ed", stroke_width=1)
        label(x - 9, 382, str(tick), 14)
    for top, headline, values in groups:
        label(30, top + 8, headline, 18, 700)
        for i, (caption, value, shade) in enumerate(zip(phrases, values, colors, strict=True)):
            y = top + 32 + i * 22
            label(30, y + 5, caption, 15)
            add("circle", cx=x_pos(value), cy=y, r=6, fill=shade)
            label(x_pos(value) + 10, y + 5, pretty(value, 3), 14)
    add("line", x1=x_pos(full["lo_bp"]), x2=x_pos(full["hi_bp"]), y1=203, y2=203,
        stroke="#26394c", stroke_width=5, stroke_linecap="round")
    label(30, 209, "Все 176 пар, границы", 15)
    label(x_pos(full["hi_bp"]) + 10, 209, f"{pretty(full['lo_bp'], 3)} … {pretty(full['hi_bp'], 3)}", 14)
    label(30, 408, "Слева от нуля потеря у бустинга меньше", 15)
    (out / "figure.svg").write_bytes(ET.tostring(graphic, encoding="utf-8") + b"\n")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = dict(revision=REVISION, static_status="UNKNOWN", strict_gate="STOP", annual_attempts="CLOSED",
                  new_run="NOT_GRANTED", actual_payment="UNKNOWN", actual_spendability="UNKNOWN", release_at_utc="UNKNOWN")
    try:
        cash.need(root.resolve() == cash.ROOT, "root", "REPOSITORY_ROOT_MISMATCH")
        status["input_manifest_sha256"] = pins(root)
        result = cash.analyze(root / OBS, root / FORECASTS, None)
        status.update(static_status=result["status"], summary=result["summary"], issues=result["issues"])
        write_table(out, "bounds", result["rows"])
        for name, table in result["tables"].items():
            write_table(out, name, table)
        if result["status"] == "OK":
            q = result["summary"]
            cash.need((q["panel_keys"], q["complete_keys"], q["observed"], q["unknown"], q["incomplete_keys"])
                      == (192, 176, 174, 2, 16), "pinned_inputs", "UNEXPECTED_PINNED_COUNTS")
            (out / "diploma.md").write_text(chapter(result), encoding="utf-8")
            draw(result, out)
    except cash.Issue as err:
        status["static_status"] = "STOP"
        status.setdefault("issues", []).append(err.row)
    finally:
        (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return status


if __name__ == "__main__":
    status = run(Path(sys.argv[1]), Path(sys.argv[2]))
    if status["static_status"] != "OK":
        raise SystemExit(1)
