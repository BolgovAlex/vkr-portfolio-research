"""Материал для главы о парном выборе при условных издержках"""

from fractions import Fraction


def number(value, places=9):
    return format(Fraction(value), f".{places}f").replace(".", ",")


def section(summary, scores, sweep):
    known = summary["statuses"]["CONDITIONAL"]
    missing = summary["statuses"]["UNKNOWN"]
    no_horizon = summary["statuses"]["NO_HORIZON"]
    days = summary["full_horizon_dates"]
    main = summary["main_brier_grid"]
    common = summary["nearest_pair_roots"]["COMMON"]
    one = summary["nearest_pair_roots"]["ONE_SIDE"]
    base = next(row for row in main if row["mode"] == "COMMON" and row["shift_bp"] == 0)
    full_scope = next(row for row in sweep if (row["scope"], row["mode"], row["domain"])
                      == ("ALL", "ONE_SIDE", "GRID_RANGE"))
    year_switches = [row for row in sweep if row["scope"] in {"2019", "2020", "2021"}
                     and row["mode"] == "ONE_SIDE" and row["domain"] == "GRID_RANGE"
                     and row["status"] == "OPPOSITE_MODEL"]
    switches = "\n".join(
        f"| {r['scope']} | {number(r['first_bp'], 6)} | {number(r['left_delta'])} | "
        f"{number(r['at_delta'])} | {number(r['right_delta'])} | {number(r['witness_bp'], 6)} |"
        for r in year_switches
    )
    table = []
    for row in main:
        mode, bp = row["mode"], row["shift_bp"]
        if mode == "NO_COST":
            continue
        label = "Общий" if mode == "COMMON" else "Только у лидера"
        order, pair_model = row["order_flip_vs_fee"], row["pair_model_flip_vs_fee"]
        frequency = number(Fraction(order * 100, known), 3)
        date_model = summary["daily_strict_model_switches"][mode][str(bp)]
        table.append(f"| {label} | {bp} | {order} ({frequency}%) | {number(row['delta'])} | {pair_model} | {date_model} |")
    table = "\n".join(table)
    availability = [
        row for row in scores if row["scope"] == "ALL" and row["mode"] == "COMMON" and row["shift_bp"] == 0
    ]
    pooled = next(row for row in availability if row["weight"] == "PAIR_EQUAL")
    complete = next(row for row in availability if row["weight"] == "COMPLETE_DATES")
    excluded = next(row for row in scores if (row["scope"], row["mode"], row["shift_bp"], row["weight"])
                    == ("ALL_EXCL_CHANGE", "COMMON", 0, "DATE_EQUAL"))
    stress_2021 = {row["scope"]: row["delta"] for row in scores
                   if row["scope"] in {"2021", "2021_EXCL_CHANGE"} and row["mode"] == "ONE_SIDE"
                   and row["shift_bp"] == 100 and row["weight"] == "DATE_EQUAL"}
    root_counts = summary["root_reason_counts"]
    common_cross = root_counts["common_reason"].get("CROSS", 0)
    one_cross = root_counts["one_side_reason"].get("CROSS", 0)
    left_gap = Fraction(one["left_gap_exact"]) * 10_000
    right_gap = Fraction(one["right_gap_exact"]) * 10_000

    return f"""# Может ли умеренный сдвиг цены изменить вывод о выборе акции

Сравниваем H и B на заранее заданных парах американских акций из трех отдельных стартов 2019, 2020 и 2021 годов. К моменту решения известен состав для сравнения и доступны парные вероятности из 60 сценариев каждого прогноза. Условный исход известен после выхода, на первом закрытии после следующего сигнала. Входом служит первое закрытие после текущего сигнала. Это переменный месячный срок между решениями. За {days} полных срока известны оба исхода у {known} из {known + missing} пар, у {missing} есть UNKNOWN, еще {no_horizon} пар не имеют полного горизонта

## Точный порог

Пусть $E$ и $X$ - цены входа и выхода, $D$ - валовое начисленное право на акцию в той же денежной единице, $f=0.0003$ - комиссия на каждую сторону. При доле неблагоприятного сдвига $s$ цена входа растет, цена выхода снижается. Обозначим $a=X(1-f)/(E(1+f))$, $b=D/(E(1+f))$. Коэффициент роста равен $(a(1-s)+b)/(1+s)$, доходность меньше на единицу. Право входит в числитель один раз, отдельно от комиссии [План расчета](../../../PLAN.md)

При одинаковом сдвиге обеих акций знак разницы определяется числителем $(1-s)c+sd$, где $c=(a_i+b_i)-(a_j+b_j)$, а $d=b_i-b_j$. Знаменатель $1+s$ положителен. Если $c$ ненулевое, порядок сохраняется на всем $0\\leq s<1$ тогда и только тогда, когда $cd\\geq0$. В том числе, одинаковые нормированные права дают $d=0$. При $a_i-a_j\\ne0$ первое равенство решает $s=c/(a_i-a_j)$ и учитывается только внутри разрешенной области. При $c=0$ равенство наступает уже в начале, а при $c=d=0$ сохраняется во всей области

При ухудшении только у победителя после комиссии $w$ и неизменной второй акции $l$ первое равенство равно $(a_w+b_w-a_l-b_l)/(a_w+a_l+b_l)$. Оно входит в область положительных цен при $b_w<2(a_l+b_l)$. Если после комиссии исход равный, одностороннего победителя нет и ничья сохраняется. Пороги и проверки с обеих сторон даны в точных дробях [Пороги пар](thresholds.csv), [Проверки у порогов](roots.csv)

## Результат по сохраненным исходам

Нулевые издержки воспроизвели порядок {summary['zero_cost_matches']} из {known} известных пар. Комиссия сама по себе изменила {summary['fee_only_order_changes']} направлений. У {known - common_cross} пар строгий порядок сохраняется при любом общем сдвиге внутри модели. У остальных {common_cross} первый порог начинается с {number(common['shift_bp'], 6)} б.п. на каждую сторону, выше заданной сетки. Односторонний порог существует у {one_cross} пар, минимальный равен {number(one['shift_bp'], 6)} б.п.

Вероятности при сдвиге постоянны. Оценка Брайера при ничьей - полусумма двух ошибок за строгие исходы. Разность B минус H положительна, когда ошибка H меньше. При комиссии без сдвига средние по {base['dates_scored']} датам ошибки H и B составили {number(base['h_score'])} и {number(base['b_score'])}. У обоих ошибка выше 0,25, которую дает постоянная вероятность 50%. Разность при равном весе пар равна {number(pooled['delta'])}, на {complete['dates_scored']} полных датах с известными 120 парами - {number(complete['delta'])}, после исключения смены состава 31.08.2021 при равном весе остальных дат - {number(excluded['delta'])} [Все способы взвешивания](scores.csv)

| Режим | Сдвиг цены на сторону, б.п. | Строгие смены порядка из {known} | B минус H, среднее дат | Смены лучшей модели по парам | Смены лучшей модели по датам |
| --- | ---: | ---: | ---: | ---: | ---: |
{table}

Итог по трем годам на сетке остается в пользу H. Проверка всех точных порогов до 100 б.п. дает ближайшую к равенству разность {number(full_scope['closest_delta'])} при границе {number(full_scope['closest_bp'], 6)} б.п. одностороннего сдвига. На отдельных годах внутри той же сетки есть интервалы, где предпочтение меняется с H на B, хотя в узлах сетки за эти годы H сохраняет преимущество. При 100 б.п. итог 2021 года почти равный ({number(stress_2021['2021'], 12)} в пользу H). Без даты смены состава то же сравнение дает {number(stress_2021['2021_EXCL_CHANGE'])} в пользу H [Сетка](grid.csv), [Оценки по датам](daily.csv)

| Год | Первый порог, б.п. | B минус H слева | В точке | Сразу справа | Пример с B как лидером, б.п. |
| --- | ---: | ---: | ---: | ---: | ---: |
{switches}

Эти переходы считаются на разбиении по всем точным порогам пар, с отдельным состоянием в точке ничьей и на открытом интервале справа. Таблица границ содержит также весь диапазон $0\\leq s<1$ и вариант без смены состава 31.08.2021 [Точные границы оценки](sweep.csv)

## Пример на одном сроке

Сигнал {one['signal']}, вход {one['entry']}, выход {one['exit']}. У {one['security_i']} вход {number(Fraction(one['entry_i_cents']) / 100, 2)} USD, выход {number(Fraction(one['exit_i_cents']) / 100, 2)} USD и право {number(one['rights_i_usd'], 4)} USD. У {one['security_j']} соответствующие величины составляют {number(Fraction(one['entry_j_cents']) / 100, 2)}, {number(Fraction(one['exit_j_cents']) / 100, 2)} и {number(one['rights_j_usd'], 4)} USD. При ухудшении обеих цен только у лидера после комиссии порог в долях равен {one['shift_exact']}, или {number(one['shift_bp'], 9)} б.п. В пробах {number(one['left_bp'], 9)} и {number(one['right_bp'], 9)} б.п. разность доходностей первого и второго равна {number(left_gap)} и {number(right_gap)} б.п. от соответствующих входных баз. В точке разность равна нулю

H оценивал вероятность победы первого выпуска в {number(Fraction(one['h_probability_exact']) * 100, 3)}%, B - в {number(Fraction(one['b_probability_exact']) * 100, 3)}%. По мере пересечения порога разность ошибок меняется с {number(Fraction(one['left_delta_exact']))} до {number(Fraction(one['right_delta_exact']))}. Этот пример показывает, почему устойчивость сравнения прогноза лучше проверять по точным порогам и с общим набором пар

## Область применения

Парные исходы взяты из R80 и условны. Неизвестные выпуски и незавершенные сроки остаются отдельными случаями. Пары одной даты зависимы. Односторонний стресс выбирает победителя после выхода для каждой пары отдельно. Оба режима задают сценарии, а фактическое исполнение и величина проскальзывания остаются UNKNOWN. Результат относится к данным разработки и качеству парного выбора до формирования портфеля [Недоступные исходы](unavailable.csv)
"""
