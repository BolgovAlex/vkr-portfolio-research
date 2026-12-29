"""Сводки точных оценок и отделенные вымышленные примеры"""

from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction as F

from bounds import A_MIN, CAP, FEE, GAMMA, K, MODES, VARIANTS, YEARS, literal, strict_status


KEY = ("year", "signal", "model", "security_id")
COMPARISON_FIELDS = (*KEY, "ordinal", "tightening", "box_status", "total_status",
                     "covariance_tightening_separate", "covariance_tightening_once",
                     "capital_tightening_separate", "capital_tightening_once")


def index(rows, columns):
    indexed = {tuple(row[name] for name in columns): row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError(f"повтор ключа {columns}")
    return indexed


def decimal_bp(value, places=6):
    exact = F(value) * 10_000
    with localcontext() as context:
        context.prec = 48
        displayed = Decimal(exact.numerator) / Decimal(exact.denominator)
        return f"{displayed:.{places}f}".replace(".", ",")


def assessed(rows):
    return all(row["upper"] != "UNKNOWN" for row in rows)


def paired(bounds, components):
    estimates = index(bounds, (*KEY, "variant"))
    exact_parts = index(components, (*KEY, "variant", "mode"))
    comparisons = []
    for key in sorted({tuple(row[name] for name in KEY) for row in bounds}):
        box, total = (estimates[(*key, variant)] for variant in VARIANTS)
        if not assessed((box, total)):
            comparisons.append(dict(zip(KEY, key, strict=True), ordinal=box["ordinal"], tightening="UNKNOWN",
                                    box_status=box["status"], total_status=total["status"]))
            continue
        delta = F(total["upper"]) - F(box["upper"])
        detail = {}
        for mode in MODES:
            box_parts, total_parts = (exact_parts[(*key, variant, mode)] for variant in VARIANTS)
            covariance = F(total_parts["covariance_term"]) - F(box_parts["covariance_term"])
            capital = F(total_parts["capital_term"]) - F(box_parts["capital_term"])
            upper_delta = F(total_parts["upper"]) - F(box_parts["upper"])
            if min(covariance, capital) < 0 or covariance + capital != upper_delta:
                raise ArithmeticError(f"разложение потолка не совпало {key}/{mode}")
            detail[f"covariance_tightening_{mode}"] = literal(covariance)
            detail[f"capital_tightening_{mode}"] = literal(capital)
        if delta < 0 or (total["status"] == "STRICT" and box["status"] != "STRICT"):
            raise ArithmeticError(f"предел с потолками слабее {key}")
        comparisons.append(dict(zip(KEY, key, strict=True), ordinal=box["ordinal"], tightening=literal(delta),
                                box_status=box["status"], total_status=total["status"], **detail))
    return comparisons, exact_parts


def variant_stats(rows, parts):
    counts = Counter(strict=0, unknown=0, columns=0, unassessed=0, negative_mean_both=0,
                     covariance_nonzero=0, capital_nonzero=0, covariance_changes_strict_status=0,
                     capital_changes_strict_status=0, mean_only_strict_lost=0)
    mean_values, cov_values, capital_values = [], [], []
    for row in rows:
        counts["columns"] += 1
        counts[row["status"].lower()] += 1
        modes = [parts[tuple(row[field] for field in KEY) + (row["variant"], mode)] for mode in MODES]
        if not assessed(modes):
            counts["unassessed"] += 1
            continue
        means = [F(item["mean"]) for item in modes]
        cov = [F(item["covariance_term"]) for item in modes]
        capital = [F(item["capital_term"]) for item in modes]
        mean_values.extend(means)
        cov_values.extend(cov)
        capital_values.extend(capital)
        strict_without_cov = strict_status(means[0] + capital[0], means[1] + capital[1])
        strict_without_capital = strict_status(means[0] + cov[0], means[1] + cov[1])
        counts["negative_mean_both"] += strict_status(*means) == "STRICT"
        counts["covariance_nonzero"] += any(cov)
        counts["capital_nonzero"] += any(capital)
        counts["covariance_changes_strict_status"] += strict_without_cov != row["status"]
        counts["capital_changes_strict_status"] += strict_without_capital != row["status"]
        counts["mean_only_strict_lost"] += strict_status(*means) == "STRICT" and row["status"] != "STRICT"

    def span(values):
        return [literal(min(values)), literal(max(values))] if values else None

    return {**counts, "mean_range": span(mean_values), "covariance_range": span(cov_values),
            "capital_range": span(capital_values)}


def summarize(bounds, components, matrices):
    comparisons, parts = paired(bounds, components)
    sections = {}
    for year in (*YEARS, "all"):
        own_bounds = [row for row in bounds if year == "all" or row["year"] == year]
        own_pairs = [row for row in comparisons if year == "all" or row["year"] == year]
        tests = [row for row in own_pairs if row["tightening"] != "UNKNOWN"]
        year_matrices = [row for row in matrices if year == "all" or row["year"] == year]
        sections[year] = dict(
            windows=len(year_matrices), columns=len(own_pairs), of_which_both_bounds_known=len(tests),
            verified_matrices=2 * len(year_matrices),
            stricter_bound=sum(F(row["tightening"]) > 0 for row in tests),
            covariance_tightened=sum(any(F(row[f"covariance_tightening_{mode}"]) > 0 for mode in MODES) for row in tests),
            capital_tightened=sum(any(F(row[f"capital_tightening_{mode}"]) > 0 for mode in MODES) for row in tests),
            changed_strict_status=sum(row["box_status"] != row["total_status"] for row in tests),
            min_gross_lower=literal(min(F(row[f"{mode}_gross_lower"]) for row in year_matrices for mode in MODES))
            if year_matrices else "UNKNOWN",
            by_variant={variant: variant_stats([row for row in own_bounds if row["variant"] == variant], parts)
                        for variant in VARIANTS},
            maximum_tightening=max(tests, key=lambda row: F(row["tightening"])) if tests else None,
        )
    return sections, comparisons


def synthetic_examples():
    """Два точных контрпримера к выводу из отрицательного среднего"""
    t = CAP
    covariance = -F(9, 100)
    mean_i = -F(1, 1000)
    # Сценарии с двумя симметричными исходами по 30 строк
    a = 1 / (1 + 2 * t * FEE)
    reduced_a = 1 / (1 + t * FEE)
    value = a * (1 + t * mean_i)
    reduced = reduced_a - F(GAMMA, 2) * reduced_a**2 * t**2 * (-covariance)
    change_covariance = (value - reduced) / (a * t)

    # Входящая доля ровно на заданной положительной доле, удаление требует продажи
    mean_i_fee = -F(1, 10_000)
    change_fee = (1 + t * mean_i_fee - (1 - FEE * t)) / t
    return {
        "negative_covariance": dict(mean_i=literal(mean_i), variance_i=literal(-covariance),
                                    covariance=literal(covariance), capital=literal(a),
                                    reduced_capital=literal(reduced_a), change_per_unit=literal(change_covariance)),
        "capital_from_sale": dict(mean_i=literal(mean_i_fee), covariance="0/1", capital="1/1",
                                  reduced_capital=literal(1 - FEE * t), change_per_unit=literal(change_fee)),
    }


def section(sections, components, synthetic):
    totals = sections["all"]
    top = totals["maximum_tightening"]
    if top is None:
        return "# Граница Марковица\n\nДостаточных подтвержденных входов для численной оценки нет. Статус UNKNOWN\n"
    parts = index(components, (*KEY, "variant", "mode"))
    witness = tuple(top[field] for field in KEY)
    box = parts[(*witness, "BOX", "separate")]
    total = parts[(*witness, "TOTAL", "separate")]
    lines = []
    for year, row in sections.items():
        name = "Оба" if year == "all" else year
        group = row["by_variant"]["BOX"]
        maximum = decimal_bp(row["maximum_tightening"]["tightening"]) if row["maximum_tightening"] else "UNKNOWN"
        lines.append(f'| {name} | {row["columns"]} | {row["stricter_bound"]} | {maximum} | '
                     f'{row["changed_strict_status"]} | {group["covariance_nonzero"]} | {group["capital_nonzero"]} |')
    table = "\n".join(lines)
    minimum_mean = totals["by_variant"]["BOX"]["mean_range"][0]
    cov_change = F(total["covariance_term"]) - F(box["covariance_term"])
    capital_change = F(total["capital_term"]) - F(box["capital_term"])
    cov_example, fee_example = synthetic["negative_covariance"], synthetic["capital_from_sale"]
    return f"""# Когда прогноз исключает положительную непрерывную долю в задаче Марковица

Проверка охватывает {totals["columns"]} колонки истории на {totals["windows"]} сигналах США. Для каждой восстановлены матрицы из 60 совместных строк с массой $1/60$. Совпали {totals["verified_matrices"]} SHA-256 по двум арифметикам интерполяции. Источник history общий для H и M. Контрольные хеши пригодны для сверки состава и матриц двух задач. [Контроль матриц](matrix_hashes.csv)

Пусть $z$ задает доли относительно капитала после комиссии $A$, $c$ обозначает входящие доли, а $e$ долю обязательного выхода. При $f=3/10000$ функция $G_z(a)=a+f(e+\\sum_j|az_j-c_j|)$ имеет наклон между любыми двумя точками не ниже $1-0,8f$. При $a=0$ она меньше единицы из условия $e+\\sum_j c_j\\le2$, при $a=1$ не меньше единицы. Решение $G_z(A)=1$ существует и единственно. Из оборота не выше $2+0,8A$ следует $1-2,8f\\le A\\le1$. Для $y$, полученного обнулением $t=z_i>0$, в точке $A$ меняется только один модуль. Обратное неравенство треугольника дает $|G_y(A)-G_z(A)|\\le fAt$. Нижний наклон дает $|A'-A|\\le At k$, где $G_y(A')=1$ и $k=f/(1-0,8f)={literal(K)}$. При удалении доли сохраняются пределы $0,1$ на выпуск и $0,8$ на сумму. В обоих портфелях все 16 столбцов с доходностями не ниже $-1$ дают валовой множитель хотя бы $({literal(A_MIN)})/5=0,199832$, выше сценарного пола $10^{{-9}}$

Для цели $Q(a,z)=a(1+\\mu^\\top z)-3a^2z^\\top C z/2$ разложение при фиксированном $A$ дает
$$(Q(A,z)-Q(A,y))/(At)=\\mu_i-3A(Cy)_i-3At C_{{ii}}/2$$
Дисперсия $C_{{ii}}$ неотрицательна, поэтому последний член можно опустить в верхней оценке. Отрицательная ковариация с другими долями дает добавку не выше $3S(-C_i)$, поскольку $A\\le1$. Для фиксированного $y$ производная по капиталу равна $1+\\mu^\\top y-3a y^\\top C y$. Модуль среднего ограничен $\\max(S(\\mu),S(-\\mu))$. Дисперсия не больше второго момента, который ограничен средним $V$ по сценариям от $\\max(S(R),S(-R))^2$. Значит, на всем отрезке между $A$ и $A'$ модуль производной не выше $M=1+\\max(S(\\mu),S(-\\mu))+3V$. При любом знаке $A'-A$ изменение капитала добавляет не больше $kM$ на единицу $At$. Получается предел $\\mu_i+3S(-C_i)+kM$. Во всех членах для $y$ исключается столбец $i$

В BOX скалярное произведение ограничено суммой до восьми наибольших положительных коэффициентов, умноженной на $0,1$. При сохранении суммы долей перенос доли к большему коэффициенту увеличивает произведение вплоть до индивидуального потолка. В TOTAL используется $0,8$ от наибольшего положительного коэффициента. Предел BOX не выше TOTAL в каждом из членов, включая квадрат неотрицательного ограничения второго момента. Сравнение сохраняется при взятии максимума двух интерполяций. Статус STRICT требует точного отрицательного максимума

| Старт | Колонки | BOX дает меньший предел | Максимальное уменьшение, б.п. | Смены строгого статуса | Добавка ковариации выше нуля в BOX | Добавка капитала выше нуля в BOX |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{table}

Добавка считается положительной для колонки, если она выше нуля хотя бы в одной интерполяции. Смена статуса при удалении одной добавки проверяется при сохранении другой и по обеим интерполяциям

В каждой колонке среднее положительно в обеих интерполяциях. Наименьшее среднее составляет около {decimal_bp(minimum_mean)} б.п. Поэтому ни полная граница, ни отдельное удаление ковариационной или денежной добавки не дают строгого исключения на этих данных. Для {top["signal"]}, {top["security_id"]}, в separate верхний предел снижается примерно с {decimal_bp(total["upper"])} до {decimal_bp(box["upper"])} б.п. на единицу доли $At$. Ковариационная часть дает около {decimal_bp(cov_change)} б.п. этого снижения, часть капитала около {decimal_bp(capital_change)} б.п. [Границы](bounds.csv) и [разложение](components.csv)

Отрицательное среднее может сопутствовать положительному вкладу. В вымышленном примере с двумя равновероятными наборами доходностей $R_i=-0,001\\pm0,3$ и $R_j=\\mp0,3$ две доли по 0,1 гасят колебание. При пустых входящих остатках добавление $i$ повышает цель на {decimal_bp(cov_example["change_per_unit"])} б.п. на единицу $At$. В другом вымышленном примере с постоянной доходностью $-0,0001$ сохранение входящей доли 0,1 экономит комиссию продажи. Выигрыш составляет {decimal_bp(fee_example["change_per_unit"])} б.п. на единицу $At$. [Вымышленные числа и точные разности](synthetic_examples.json)

Все {totals["columns"]} колонки в наблюдаемой выборке имеют статус UNKNOWN для строгого исключения. Даже строгая граница относилась бы к непрерывной цели при указанных предпосылках. Целые количества, прежние остатки и фактическая потребность в цене или событии остаются отдельными вопросами
"""
