"""Публикация сводных величин только при достаточной поддержке"""

from math import fsum


def sign(value):
    return int(value > 0) - int(value < 0)


def support(values):
    return sum(v != 0 for v in values)


def minus(x, y):
    return tuple(a - b for a, b in zip(x, y, strict=True))


def weighted(x, w):
    return tuple(a * b for a, b in zip(x, w, strict=True))


def releasable(parts, prior):
    # Проверяем компоненты и соседние агрегаты до перевода в процентные пункты
    seen = list(prior)
    for row in parts:
        if support(row) < 5:
            return False
        for other in seen:
            for direction in (1, -1):
                n = sum(a != direction * b for a, b in zip(row, other, strict=True))
                if 0 < n < 5:
                    return False
        seen.append(row)
    return True


def pct(value):
    return round(100 * value, 6)


def disclosure(pair, x, y, wx, wy, result, public):
    """Связанные поля одного разложения выходят совместно или скрываются"""
    a, b = weighted(x, wx), weighted(y, wy)
    own = minus(a, b)
    ok = releasable((a, b, own), public)
    if ok:
        public.extend((a, b, own))
    row = dict(pair=pair, windows=len(x), own_status="OK" if ok else "SUPPRESSED",
               x_es_pct=pct(fsum(a)) if ok else None, y_es_pct=pct(fsum(b)) if ok else None,
               own_pp=pct(result["own"]) if ok else None, own_sign=sign(result["own"]))

    for name, cross in (("paired", weighted(x, wy)), ("reverse", weighted(y, wx))):
        # Обе поправки прибавляются к своей парной разности
        if name == "paired":
            diff, correction = minus(cross, b), minus(a, cross)
        else:
            diff, correction = minus(a, cross), minus(cross, b)
        block = (cross, diff, correction)
        allowed = ok and releasable(block, public)
        if allowed:
            public.extend(block)
        row[name + "_status"] = "OK" if allowed else "SUPPRESSED"
        row[name + "_sign"] = sign(result[name])
        row[name + "_support"] = support(diff)
        row[name + "_correction_support"] = support(correction)
        row[name + "_cross_pct"] = pct(fsum(cross)) if allowed else None
        row[name + "_pp"] = pct(result[name]) if allowed else None
        row[name + "_correction_pp"] = pct(fsum(correction)) if allowed else None

    common = tuple(map(min, wx, wy))
    # Не раскрываем малую массу и ее дополнение через вычитание из единицы
    counts = [support(common), support(minus(wx, common)), support(minus(wy, common))]
    show = not any(0 < n < 5 for n in counts)
    row.update(shared_windows=counts[0], x_tail_windows=support(wx), y_tail_windows=support(wy),
               overlap_status="OK" if show else "SUPPRESSED",
               overlap_pct=pct(result["overlap"]) if show else None)
    return row


def section(data):
    hm, bh, bm = data["comparisons"]
    history, first, _ = data["stability"]
    scope = data["scope"]

    def show(value, signed=True):
        if value is None:
            return "скрыто"
        formatted = f"{value:+.3f}" if signed else f"{value:.3f}"
        return formatted.replace(".", ",")

    def table_line(row):
        keys = ("own_pp", "paired_pp", "paired_correction_pp",
                "reverse_pp", "reverse_correction_pp")
        fields = [show(row[k]) for k in keys]
        if row["overlap_pct"] == 100 and not row["paired_correction_support"]:
            fields[1:] = ["та же разность", "нет", "та же разность", "нет"]
        return "| " + " | ".join([row["pair"], *fields]) + " |"

    table = "\n".join(map(table_line, (hm, bh, bm)))
    return f"""### Зависит ли сравнение годовых потерь от выбора худших окон

На данных разработки США с конца декабря 1996 года по июнь 2019 года средняя потеря в худших 5% годовых окон (ES95) составила {show(hm['x_es_pct'], False)}% у исторического Келли (H), {show(hm['y_es_pct'], False)}% у Марковица (M) и {show(bh['x_es_pct'], False)}% у Келли с бустингом (B). На {scope['windows']} перекрывающихся окнах разность H и M равна **{show(hm['own_pp'])} п.п.** В хвосты H и M вошли одни и те же {hm['shared_windows']} окон с одинаковыми весами. Меньшая потеря H в этом сравнении целиком объясняется разностью результатов в одни и те же периоды

Для каждой пары первый счет обозначает кандидата, второй служит контролем. Если сначала сравнить счета на худших окнах контроля, переход к собственному хвосту кандидата может лишь увеличить разность потерь. При обратном выборе общих окон поправка неположительна. В каждой строке разность ES равна сумме двух столбцов в любом из этих разложений. Все числа приведены в процентных пунктах. Из-за округления сумма может отличаться на 0,001 п.п.

| Пара | Разность ES | На хвосте контроля | Поправка за кандидата | На хвосте кандидата | Поправка за контроль |
|---|---:|---:|---:|---:|---:|
{table}

На худших окнах H бустинг терял в среднем {show(bh['paired_cross_pct'], False)}%, разность с H составила {show(bh['paired_pp'])} п.п. Но из {bh['x_tail_windows']} окон хвоста B с хвостом H совпали только {bh['shared_windows']}. Общая масса с учетом дробного веса составила {show(bh['overlap_pct'], False)}%. Переход к худшим окнам самого B добавил {show(bh['paired_correction_pp'], False)} п.п. и изменил знак разности. То же произошло при сравнении с M. Поэтому результат в плохие для контроля годы не определяет, у какого счета меньше собственный риск потерь

#### Чувствительность к месяцу старта

Если брать каждое двенадцатое окно, получаются группы неперекрывающихся лет с разным месяцем старта. В {history['own_negative']} из 12 таких групп (фаз), включая январскую, ES у H ниже, чем у M. При декабрьском старте она выше. У B по сравнению с каждым из двух контролей ES ниже в {first['own_negative']} фазах, включая календарные годы, и выше в {first['own_positive']}. В {first['paired_opposite_own']} фазах для каждой пары с B знак сравнения на хвосте контроля противоположен знаку разности собственных ES. Устойчивого направления по всем стартам нет ни у одной из трех пар

В расчет вошли {scope['months']} месячных переходов, включая {scope['months'] - scope['ready']} без допуска выбора акций. Использованы ранее полученные доли и комиссия 3 б.п. на каждое направление оборота, без продажи в конце. Календарная фаза включает {scope['calendar']} года. На хвост каждой фазы приходится всего 1,05 или 1,10 наблюдения по массе. Соседние годовые окна имеют 11 общих месяцев. Это описание одной истории, которое не устанавливает будущую вероятность убытка или самостоятельный эффект обучения модели"""
