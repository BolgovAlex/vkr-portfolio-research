"""Сопоставление на том же сигнале и коде, без сведений об исходах."""

from fractions import Fraction as Q
from itertools import groupby
from operator import itemgetter

from bound import CAPITAL, MODES, VARIANTS


def compare(rows):
    index = {(r["year"], r["signal"], r["security_id"], r["model"], r["variant"]): r
             for r in rows}
    keys = sorted({k[:3] for k in index})
    if len(index) != len(rows) or len(index) != 4 * len(keys):
        raise ValueError("incomplete or duplicate comparison key")
    pairs, dates = [], []
    for key in keys:
        for variant in VARIANTS:
            h, b = (index[key + (m, variant)] for m in "HB")
            if h["ordinal"] != b["ordinal"]:
                raise ValueError("different order")
            hu, bu = Q(h["upper"]), Q(b["upper"])
            pairs.append(dict(year=key[0], signal=key[1], security_id=key[2],
                              variant=variant, ordinal=h["ordinal"],
                              upper_H=h["upper"], upper_B=b["upper"],
                              status_H=h["status"], status_B=b["status"],
                              smaller="H" if hu < bu else "B" if bu < hu else "TIE",
                              different=int(h["status"] != b["status"])))
    for (year, signal), group in groupby(pairs, itemgetter("year", "signal")):
        window = list(group)
        for variant in VARIANTS:
            g = [p for p in window if p["variant"] == variant]
            if sorted(p["ordinal"] for p in g) != list(range(1, 17)):
                raise ValueError("incomplete active set")
            both, h, b, neither = (sum((p["status_H"] == "STRICT", p["status_B"] == "STRICT") == s
                                       for p in g) for s in ((1, 1), (1, 0), (0, 1), (0, 0)))
            dates.append(dict(year=year, signal=signal, variant=variant, codes=len(g),
                              both_strict=both, only_H=h, only_B=b, neither=neither,
                              H_smaller=sum(p["smaller"] == "H" for p in g),
                              B_smaller=sum(p["smaller"] == "B" for p in g)))
    return pairs, dates


def witness(pair):
    b, t = pair
    mode = max(MODES, key=lambda m: Q(b["upper_" + m]))
    return dict(signal=b["signal"], security_id=b["security_id"], ordinal=b["ordinal"],
                model=b["model"], mode=mode, mean=b["mean_" + mode],
                correction=b["correction_" + mode], capital=b["capital"],
                BOX=b["upper"], TOTAL=t["upper"])


def statistics(rows):
    by_key = {}
    for r in rows:
        key = (r["signal"], r["security_id"])
        by_key.setdefault(key, {})[r["variant"]] = r
    pairs = [(r["BOX"], r["TOTAL"]) for r in by_key.values()]
    n = len(pairs)
    if n != 192:
        raise ValueError("incomplete year")
    for box, total in pairs:
        if any(Q(box["upper_" + m]) > Q(total["upper_" + m]) for m in MODES):
            raise ValueError("non-monotone bound")
    strict = {v: sum(r[v]["status"] == "STRICT" for r in by_key.values()) for v in VARIANTS}
    upper = lambda p: Q(p[0]["upper"])
    gain = lambda p: Q(p[1]["upper"]) - upper(p)
    means = [max(Q(b["mean_" + m]) for m in MODES) for b, _ in pairs]
    # Если интервал округления задевает ноль, вывод по среднему с комиссией нельзя подписать
    if any(0 <= x + CAPITAL < Q(1, 10**40) for x in means):
        raise ValueError("mean too close to fee boundary")
    return dict(columns=n, strict=strict, unknown={v: n - strict[v] for v in VARIANTS},
                tighter=sum(gain(p) > 0 for p in pairs),
                new_strict=sum(b["status"] == "STRICT" and t["status"] == "UNKNOWN" for b, t in pairs),
                negative_mean=sum(x < 0 for x in means),
                negative_mean_plus_capital=sum(x + CAPITAL < 0 for x in means),
                minimum=witness(min(pairs, key=upper)), maximum=witness(max(pairs, key=upper)),
                closest_zero=witness(min(pairs, key=lambda p: abs(upper(p)))),
                largest_gain=witness(max(pairs, key=gain)))


def describe(rows, checks, pairs, dates) -> dict:
    result = {}
    for year in sorted({r["year"] for r in rows}):
        matched = {}
        for variant in VARIANTS:
            d = [r for r in dates if r["year"] == year and r["variant"] == variant]
            matched[variant] = {k: sum(r[k] for r in d)
                                for k in ("codes", "both_strict", "only_H", "only_B",
                                          "neither", "H_smaller", "B_smaller")}
            matched[variant]["signals_different"] = sum(r["only_H"] + r["only_B"] > 0 for r in d)
        result[year] = {m: statistics([r for r in rows if r["year"] == year and r["model"] == m])
                        for m in "HB"}
        result[year]["matched"] = matched
    floors = {v: str(min(Q(c["floor_" + m]) for c in checks if c["variant"] == v for m in MODES))
              for v in VARIANTS}
    status = {v: {s: sum(r["status"] == s for r in rows if r["variant"] == v)
                  for s in ("STRICT", "UNKNOWN")} for v in VARIANTS}
    disagreement = sum((Q(r["upper_separate"]) < 0) != (Q(r["upper_once"]) < 0) for r in rows)
    # Примеры выбираются по самим оценкам, без обращения к будущим исходам
    key = itemgetter("year", "signal", "model", "security_id")
    totals = {key(r): r for r in rows if r["variant"] == "TOTAL"}
    cases = [(b, totals[key(b)]) for b in rows if b["variant"] == "BOX"]
    changes = [p for p in cases if p[0]["status"] != p[1]["status"]]
    near = min(changes, key=lambda p: abs(Q(p[0]["upper"])))
    inconclusive = next(p for p in cases if p[0]["status"] == "UNKNOWN"
                        and max(Q(p[0]["mean_" + m]) for m in MODES) + CAPITAL < 0)
    snapshots = {(c["year"], c["signal"], c["model"]) for c in checks}
    return dict(status="OK", stops=0, signals=len(dates)//2, snapshots=len(snapshots),
                matched_codes=len(pairs)//2, verified_matrices=len(snapshots)*len(MODES), rows=len(rows),
                method_columns=len(cases), counts=status, by_year=result,
                tighter=sum(Q(b["upper"]) < Q(t["upper"]) for b, t in cases),
                new_strict=len(changes), min_gross_floor=floors,
                mode_sign_disagreements=disagreement,
                near_switch=witness(near), mean_example=witness(inconclusive),
                capital_term=str(CAPITAL), unit="natural log difference per 1.0 of removed share",
                rounding="upward 40 decimal places after exact sums",
                restrictions=["no holdings or trading inference", "no link to missing inputs",
                              "UNKNOWN is not a positive allocation"])


def bp(x):
    return f"{float(10_000 * Q(x)):.5f}".replace(".", ",")


def section(meta):
    years = meta["by_year"]
    lines = []
    for year, group in years.items():
        for model in "HB":
            r = group[model]
            lines.append(f"| {year} | {model} | {r['columns']} | {r['negative_mean']} | "
                         f"{r['negative_mean_plus_capital']} | {r['strict']['TOTAL']} | "
                         f"{r['strict']['BOX']} | {r['new_strict']} | {r['unknown']['BOX']} |")
    table = "\n".join(lines)
    s19, s21 = (years[y]["matched"]["BOX"] for y in ("2019", "2021"))
    mean, near = meta["mean_example"], meta["near_switch"]
    low = years["2021"]["B"]["minimum"]
    high = years["2019"]["B"]["maximum"]
    gain = max((group[m]["largest_gain"] for group in years.values() for m in "HB"),
               key=lambda w: Q(w["TOTAL"]) - Q(w["BOX"]))
    neg = sum(group["B"]["negative_mean"] for group in years.values())
    neg_fee = sum(group["B"]["negative_mean_plus_capital"] for group in years.values())
    only_b = s19["only_B"] + s21["only_B"]
    return f"""## Когда прогноз Келли доказывает невыгодность положительной доли

При прогнозе с бустингом (B) для {only_b} из {meta['matched_codes']} сочетаний даты и выпуска любая положительная непрерывная доля строго проигрывает ее удалению при сохранении других долей от капитала после комиссии. У исторического прогноза (H) на тех же выпусках критерий ни разу не дал строгого вывода. Это различие в том, что можно доказать до получения счета. Оно не показывает, какой метод заработал больше

### Сколько выводов добавляет ограничение по выпуску

Для каждого старта взяты 12 сигналов и по 16 активных выпусков. Столбцы с отрицательным средним и средним с поправкой на капитал показывают промежуточные проверки на обеих интерполяциях. Строгий результат требует также учесть остальные бумаги в знаменателе логарифмического прироста

| Старт | Прогноз | Пар дата-выпуск | Среднее < 0 | Среднее + C < 0 | STRICT при общем лимите | STRICT с потолком 10% | Добавилось | UNKNOWN с потолком |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{table}

Общий лимит вложений 80% допускал в оценке концентрацию всей суммы в одной бумаге. Потолок 10% уменьшил верхнюю границу для {meta['tighter']} из {meta['method_columns']} колонок. Число строгих выводов выросло с {meta['counts']['TOTAL']['STRICT']} до {meta['counts']['BOX']['STRICT']}. Из {meta['new_strict']} новых выводов {years['2019']['B']['new_strict']} относятся к старту 2019 года и {years['2021']['B']['new_strict']} к старту 2021 года

На совпадающих кодах и датах граница B ниже H в {s19['B_smaller']} из 192 случаев в 2019 году и в {s21['B_smaller']} из 192 в 2021 году. Статусы различались на {s19['signals_different']} и {s21['signals_different']} сигналах из 12 соответственно. Для сравнения границ ниже используется масштаб 10 000 × предел на единицу удаляемой доли. Наибольшее снижение при учете потолка составило примерно {bp(Q(gain['TOTAL']) - Q(gain['BOX']))} у {gain['model']} на {gain['signal']} для {gain['security_id']}, но предел остался равен примерно +{bp(gain['BOX'])}

### Что именно ограничивает критерий

Пусть t > 0 - доля бумаги i от капитала после комиссии, а y получается из исходного вектора z обнулением только этой доли. Капитал A и новый капитал A' определяются каждый заново из условия A + f(e + Σ|A zⱼ - cⱼ|) = 1 при f = 0,0003. Здесь c - доли до решения, e - доля выбывающих позиций. При их общей сумме до 2 оба капитала не ниже 0,99916. Изменение оборота ограничивает рост логарифмической разности на единицу t величиной C = k/(1 - k/10) = 30/99973, где k = f/(1 - 0,8 f)

Для остальных бумаг S(a) равна десятой части суммы до восьми наибольших положительных элементов a. В грубом варианте она равна 0,8 максимального положительного элемента. При отсутствии положительных значений обе суммы нулевые. В каждой из 60 строк прогнозных доходностей R множитель 1 + R y лежит между L = 1 - S(-R) и U = 1 + S(R). Из неравенства ln(1 + x) ≤ x следует

**[J(z) - J(y)] / t ≤ C + (1/60) Σ Rᵢ / D**, где J - средний логарифм валового множителя с комиссией, D = L при Rᵢ ≥ 0 и D = U при Rᵢ < 0

Для обеих интерполяций проверены все 16 колонок. При доходностях не ниже -1 оба валовых множителя не ниже 0,99916 / 5 = 0,199832. Только отрицательный максимум двух оценок дает STRICT. Число расхождений по признаку строгой отрицательности между интерполяциями - {meta['mode_sign_disagreements']} из {meta['rows']}. Вывод относится одновременно к точным исходным долям и к их представлению binary64 в указанной области

### Проверка на конкретных выпусках

Значения округлены для чтения. При удалении одного процентного пункта доли верхняя граница разности средних логарифмов в том же масштабе равна 0,01 от табличной оценки. Оба расчета используют только прогноз на дату сигнала

- {near['signal']}, {near['security_id']}, B, колонка {near['ordinal']}. Ближайшая к нулю смена статуса при учете потолка. Грубый предел +{bp(near['TOTAL'])} сменился на {bp(near['BOX'])}. Для определяющей интерполяции {near['mode']} среднее равно {bp(near['mean'])}, поправка за знаменатели +{bp(near['correction'])}, за капитал +{bp(near['capital'])}. Даже верхняя оценка остается отрицательной
- {mean['signal']}, {mean['security_id']}, B, колонка {mean['ordinal']}. Среднее {bp(mean['mean'])} с учетом только капитала дает {bp(Q(mean['mean']) + CAPITAL)}. Поправка за знаменатели +{bp(mean['correction'])} дает уже +{bp(mean['BOX'])}. Здесь UNKNOWN. Из {neg} отрицательных средних у B только {neg_fee} остались отрицательными после добавления C и {only_b} выдержали полную проверку
- Крайние оценки с потолком по всему массиву получены у B. Минимум {bp(low['BOX'])} относится к {low['signal']}, {low['security_id']}, максимум +{bp(high['BOX'])} к {high['signal']}, {high['security_id']}. Отбор по последующим событиям не применялся

**Почему для убытка нужен верхний знаменатель**

В вымышленном примере во всех строках Rᵢ = -1/2, у другой бумаги доходность +1, прочие нулевые. Если доля другой бумаги 0,1, то 1 + R y = 1,1. При пустом входе и 0 < t ≤ 0,1 сценарное слагаемое ln(1 - 5t/11) / t строго больше -10/21, вклад капитала не ниже -0,0003. Подстановка L = 1 дала бы ложную верхнюю границу -1/2 + C, которая меньше -10/21 - 0,0003. При отрицательном числителе наибольшее отношение получается при наибольшем знаменателе

Источник - разрешенные прогнозы США R81 history и boosted_market на сигналах с 31.12.2018 по 29.11.2019 и с 31.12.2020 по 30.11.2021, раздельные календари R82. Контрольные суммы проверены для {meta['verified_matrices']} матриц. Формулы и допуск зафиксированы в R85, подробное доказательство дано в файле PROOF.md, ключи для проверки в bounds.csv, pairs.csv и signals.csv

Строгий вывод относится к непрерывной задаче до округления. Он не подтверждает отсутствие входящей позиции, успешный выход или ненужность цен и событий. UNKNOWN оставляет вопрос открытым. Данных о фактических позициях, исполнении и сравнительной доходности этот расчет не дает
"""
