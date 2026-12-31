"""Счетчики и охраняемые сопоставления по всем годовым окнам"""

from math import fsum


def sign(x):
    return int(x > 0) - int(x < 0)


def support(xs):
    return sum(x != 0 for x in xs)


def allowed(rows, earlier):
    # В том числе разности с двумя парными контрастами R141 и другими парами
    public = list(earlier)
    for row in rows:
        if support(row) < 5:
            return False
        for other in public:
            for scale in (1, -1):
                n = sum(a != scale * b for a, b in zip(row, other, strict=True))
                if 0 < n < 5:
                    return False
        public.append(row)
    return True


def pp(value):
    return round(100 * value, 6)


def publish(scope, cases) -> dict:
    coverage, comparisons = [], []
    prior = [case["terms"][key] for case in cases.values()
             for key in ("direct", "lower", "upper")]
    for pair, case in cases.items():
        terms, counts, values = case["terms"], case["counts"], case["values"]
        diff = tuple(a - b for a, b in zip(terms["mid"], terms["linked"], strict=True))
        coverage.append(dict(pair=pair, **counts,
                             linked_support=support(terms["linked"]),
                             error_support=support(terms["error"])))
        gap_ok = (counts["monthly_support"] >= 5 and support(terms["linked"]) >= 5
                  and allowed([terms["direct"]], prior))
        batch = [terms[k] for k in ("lower", "upper", "mid", "error", "half_width")]
        show = gap_ok and not case["same"] and support(diff) >= 5 and allowed(batch, prior)
        if show:
            prior.extend(batch)
        status = "OK" if show else ("SAME_WEIGHTS" if case["same"] else "SUPPRESSED")
        error = fsum(terms["error"])
        comparisons.append(dict(
            pair=pair, status=status,
            gap_pp=pp(values["gap"]) if gap_ok else None, gap_sign=sign(values["gap"]),
            lower_pp=pp(fsum(terms["lower"])) if show else None,
            upper_pp=pp(fsum(terms["upper"])) if show else None,
            midpoint_pp=pp(values["midpoint"]) if show else None,
            midpoint_sign=sign(values["midpoint"]),
            error_pp=pp(error) if show else None, error_sign=sign(error),
            abs_bound_pp=pp(fsum(terms["half_width"])) if show else None,
        ))
    return dict(scope=scope, status="PASS", future_risk="UNKNOWN",
                coverage=coverage, comparisons=comparisons)


def section(data):
    def number(x, digits=3):
        return "скрыто" if x is None else f"{x:+.{digits}f}".replace(".", ",")

    lines = []
    for row in data["comparisons"]:
        values = [number(row[k], 6) for k in (
            "lower_pp", "gap_pp", "upper_pp", "midpoint_pp", "error_pp")]
        if row["status"] == "SAME_WEIGHTS":
            values = ["равна разности", values[1], "равна разности", "равна разности", "нет"]
        lines.append("| " + " | ".join([row["pair"], *values]) + " |")
    table = "\n".join(lines)
    main = data["comparisons"][0]
    windows, equal, other = data["coverage"]
    return f"""### Почему усреднение двух хвостов искажает разность потерь

На {data['scope']['windows']} перекрывающихся годовых окнах США средняя потеря в худших 5% наблюдений (ES95) у Келли с бустингом (B) выше, чем у исторического Келли (H), на **{number(main['gap_pp'], 6).lstrip('+')} п.п.** Если каждому окну присвоить полусумму его весов в двух хвостах, оценка составит {number(main['midpoint_pp'], 6)} п.п. Ошибка равна {number(main['error_pp'], 6)} п.п.

Чтобы распределить разность ES между окнами, для каждого окна линейно переходим от потери контроля к потере кандидата. На каждом участке с неизменным порядком потерь берем веса худших 5% и умножаем их на длину участка. Сумма таких весов по участкам показывает, какую часть разности потерь данного окна нужно учесть. Это способ разложения уже полученных результатов. Промежуточные значения не описывают новые портфели

У B и H по {windows['candidate']} окон с положительным весом в собственном хвосте. Вместе они охватывают все {windows['integrated']} окон с положительным интегральным весом. Значит, занижение разности объясняется тем, как между этими окнами перераспределяется вес. При сравнении B с Марковицем (M) также достаточно {other['integrated']} окон, но полусумма снова дает заниженную оценку. У H и M совпадают и набор из {equal['integrated']} окон, и веса. Обе границы в этой паре равны разности ES

В каждой паре из потери первого счета вычтена потеря второго. Нижняя граница получена на худших окнах второго счета, верхняя - на худших окнах первого. Ошибка равна оценке по полусумме минус разность ES. Все величины выражены в процентных пунктах и округлены после расчета

| Пара | Нижняя граница | Разность ES | Верхняя граница | По полусумме | Ошибка |
|---|---:|---:|---:|---:|---:|
{table}

Для каждого месяца из логарифма множителя контроля вычитаем логарифм множителя кандидата. Разность умножаем на логарифмическое среднее двух годовых множителей и на интегральный вес окна. Затем складываем вклады каждого месяца во все содержащие его окна. В паре B и H положительный коэффициент получили {windows['months_positive_k']} месяцев, ненулевой вклад дали {windows['monthly_support']}. Сумма месячных вкладов воспроизводит исходную разность ES

Расчет относится к одной истории разработки с декабря 1996 года по июнь 2019 года при комиссии 3 б.п. на направление оборота. Перекрывающиеся окна не являются независимыми испытаниями. Способ разложения не устанавливает причинный эффект модели или будущий риск"""
