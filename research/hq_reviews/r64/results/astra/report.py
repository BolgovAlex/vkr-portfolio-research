"""Воспроизводимые таблица и рисунок для главы о прогнозах"""

from datetime import date
from decimal import Decimal as D
from html import escape


def fmt(value, n=2):
    return f"{D(value):.{n}f}".replace(".", ",")


def day(s):
    return date.fromisoformat(s).strftime("%d.%m.%Y")


def overview(tables) -> dict:
    rows = tables["pairs"]
    omit = tables["omit"]
    ip = tables["interpolation"]
    nearest = min(omit, key=lambda x: abs(D(x["growth_bp"])))
    return dict(
        signals=len(ip), forecasts=len(tables["levels"]), pairs=len(rows), drops=len(omit),
        asset_pairs=len(tables["assets"]), matched_rank_cells=60 * 16 * len(tables["levels"]),
        closest_drop=nearest, sign_reversals=sum(r["reversal"] == "YES" for r in rows),
        sign_unknown=sum(r["reversal"] == "UNKNOWN" for r in rows + omit),
        drop_reversals=sum(r["reversal"] == "YES" for r in omit),
        max_interpolation_bp={k: format(max(abs(D(r["once_minus_separate_" + k + "_bp"]))
                                             for r in ip), "f") for k in ("mean", "drag", "growth")},
        by_mode={m: details(tables, m) for m in ("separate", "once")})


def details(tables, mode):
    rows = [r for r in tables["pairs"] if r["interp"] == mode]
    assets = [r for r in tables["assets"] if r["interp"] == mode]
    return dict(
        positive=[r["signal"] for r in rows if r["growth_sign"] == "+"],
        negative=[r["signal"] for r in rows if r["growth_sign"] == "-"],
        greater_drag=[r["signal"] for r in rows if r["drag_sign"] == "+"],
        stable={k: sum(r[k + "_stable"] == "YES" for r in rows) for k in ("growth", "mean", "drag")},
        unstable_assets=sum(r["sign_stable"] == "NO" for r in assets),
        variable_top=[r["signal"] for r in rows if r["top_kept"] < 60],
        changed_top=sum(60 - r["top_kept"] for r in rows))


def figure(rows):
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1180" height="752" viewBox="0 0 1180 752" role="img" aria-labelledby="title desc">',
           '<title id="title">Разность прогнозов при равных вложениях</title>',
           '<desc id="desc">По датам показаны логарифм среднего, средний логарифм и диапазон разности при исключении пары строк. Все диапазоны лежат по одну сторону нуля для своей даты</desc>',
           '<rect width="100%" height="100%" fill="#ffffff"/>',
           '<g font-family="Arial, sans-serif" fill="#192E46">']
    ink, gray, teal, amber = "#192E46", "#50657A", "#00746C", "#A7440A"

    def label(x, y, msg, size=16, align="start", color=ink, bold=False):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" '
                   f'font-weight="{700 if bold else 400}" fill="{color}">{escape(msg)}</text>')

    def line(x1, y1, x2, y2, color, width: float = 1):
        svg.append(f'<line x1="{x1}" x2="{x2}" y1="{y1}" y2="{y2}" stroke="{color}" stroke-width="{width}"/>')

    def circle(x, y):
        svg.append(f'<circle cx="{x}" cy="{y}" r="5.2" stroke="white" stroke-width="1" fill="{teal}"/>')

    def marker(x, y):
        svg.append(f'<path d="M{x} {y-6}v12" fill="none" stroke="{amber}" stroke-width="3"/>')

    def pos(v):
        return round(342 + 1.8 * float(v), 3)

    label(32, 44, "Как разброс сценариев меняет разницу двух прогнозов", 30, bold=True)
    label(33, 76, "Бустинг минус историческая модель, в базисных пунктах за один прогнозный интервал", 19, color=gray)
    marker(38, 111)
    label(51, 117, "Логарифмы средних", 16, color=amber)
    circle(265, 111)
    label(279, 117, "Средние логарифмы", 16, color=teal)
    line(490, 111, 524, 111, "#7896AB", 6)
    label(534, 117, "Размах после удаления одного общего сценария", 16, color=gray)
    for x, name in [(900, "Среднее"), (1019, "Разброс"), (1142, "Итог")]:
        label(x, 165, name, 16, "end", bold=True)
    label(32, 165, "Сигнал", 16, bold=True)
    for i in range(len(rows)):
        if i % 2 == 0:
            svg.append(f'<rect x="22" y="{181+40*i}" width="1136" height="40" fill="#F2F6F9"/>')
    for tick in range(-100, 251, 50):
        x = pos(tick)
        line(x, 178, x, 660, gray if not tick else "#D7E1E7", 1.6 if not tick else 1)
        label(x, 165, str(tick), 15, "middle", gray)
    for i, r in enumerate(rows):
        y = 201 + 40 * i
        x, z = pos(r["mean_bp"]), pos(r["growth_bp"])
        lo, hi = pos(r["growth_min_bp"]), pos(r["growth_max_bp"])
        label(32, y+6, day(r["signal"]), 17)
        line(lo, y+7, hi, y+7, "#7896AB", 5)
        for end in (lo, hi):
            line(end, y+3, end, y+11, gray)
        line(x, y-5, z, y-5, gray, 1.5)
        circle(z, y-5)
        marker(x, y-5)
        label(900, y+6, fmt(r["mean_bp"]), 17, "end", amber)
        label(1019, y+6, fmt(-D(r["drag_bp"])), 17, "end", gray)
        label(1142, y+6, fmt(r["growth_bp"]), 18, "end", teal, True)
    line(24, 672, 1156, 672, "#C2D3DE")
    label(32, 703, "Итог складывается из эффекта среднего и поправки за разброс. Значения округлены по отдельности", 17)
    label(32, 731, "По 5% на каждый из 16 выпусков, 20% в деньгах. Для каждой даты взяты 60 сценариев с равными весами", 16, color=gray)
    return "\n".join(svg + ["</g>", "</svg>"]) + "\n"


def section(tables, stats):
    rows = {r["signal"]: r for r in tables["pairs"] if r["interp"] == "separate"}
    jan, mar = rows["2020-01-31"], rows["2020-03-31"]
    levels = {(r["signal"], r["method"]): r for r in tables["levels"] if r["interp"] == "separate"}
    h = levels[mar["signal"], "history"]
    b = levels[mar["signal"], "boosted_market"]
    best = sorted([r for r in tables["influence"] if r["interp"] == "separate"],
                  key=lambda r: -D(r["mean_abs_12_bp"]))[:3]
    table = "\n".join(f'| {r["security_id"][6:]} | {r["dates"]} | {fmt(r["mean_abs_active_bp"])} | '
                      f'{fmt(r["mean_abs_12_bp"])} | {fmt(r["peak_abs_bp"])} |' for r in best)
    near = stats["closest_drop"]
    counts = stats["by_mode"]["separate"]
    return f"""## Как прогноз меняет оценку одного и того же портфеля

На {len(counts["positive"])} из 12 дат модель с бустингом давала более высокий ожидаемый логарифмический рост, на {len(counts["negative"])} датах выше была оценка исторической модели. Во всех случаях направление разницы определялось уже средним множителем капитала. Разброс менял величину разницы, иногда почти вдвое

Чтобы отделить влияние прогноза от выбора весов, на каждой дате с 31 декабря 2019 года по 30 ноября 2020 года я рассматриваю новое вложение из денег. После комиссии на каждую из 16 активных акций приходится 5% капитала, еще 20% остаются в деньгах. Число акций не округляется. Комиссия 3 базисных пункта от суммы покупок уменьшает логарифмический рост обеих моделей на {fmt(-D(h["entry_bp"]), 4)} базисного пункта и сокращается в разности. У полностью денежного вложения без процентов рост и потери от разброса равны нулю

Для каждой модели есть 60 равновероятных сценариев. Если $G$ обозначает множитель капитала, то $m=10^4\\ln E[G]$ оценивает рост по среднему множителю, а $g=10^4 E[\\ln G]$ учитывает весь разброс. Потеря $d=m-g$ неотрицательна по строгой вогнутости логарифма. Она равна нулю только при одинаковом множителе во всех сценариях. В разности «бустинг минус история» получаем $\\Delta g=\\Delta m-\\Delta d$. Поэтому меньшая потеря у бустинга способна сократить его отставание

![Разница прогнозных оценок по датам и диапазоны при исключении общего сценария](figure.svg)

*Рисунок. Разложение разницы за один прогнозный интервал, б.п. Показана интерполяция с раздельным округлением произведения и суммы. Полосы отражают чувствительность к удалению строки, статистический уровень доверия им не присваивается*

**31 января** эффект среднего равен {fmt(jan["mean_bp"])} б.п. Меньшая потеря от разброса у бустинга возвращает {fmt(-D(jan["drag_bp"]))} б.п., оставляя {fmt(jan["growth_bp"])} б.п. **31 марта** направление поправки противоположно. Эффект среднего достигает {fmt(mar["mean_bp"])} б.п., но потеря от разброса возрастает с {fmt(h["drag_bp"])} до {fmt(b["drag_bp"])} б.п. Ожидаемый логарифмический рост составляет {fmt(h["growth_bp"])} б.п. по исторической модели и {fmt(b["growth_bp"])} б.п. по бустингу, разница равна {fmt(mar["growth_bp"])} б.п.

### Какие акции сильнее влияют на разницу

Для каждой пары сценариев я умножаю изменение доходности акции на ее вес и наклон секущей логарифма между двумя множителями портфеля до комиссии. Если множители совпадают, используется производная. Сумма вкладов точно дает разность логарифмов. Усреднение по сценариям дает вклад каждого выпуска в разницу прогнозных оценок

Для совместного расчета обеим моделям сопоставлен один исторический интервал по проверенным рангам каждой акции. Другая перестановка сохранила бы общую разницу, но могла бы перераспределить вклады. Например, на 31 марта крупнейший вклад по модулю дает выпуск {mar["top"][6:]} с {fmt(mar["top_bp"])} б.п. Первое место по средней силе влияния на всех датах занимает другой выпуск

| CUSIP | Дат в составе | Средний модуль в составе, б.п. | Средний модуль за 12 дат, б.п. | Максимум модуля, б.п. |
|---|---:|---:|---:|---:|
{table}

В таблице приведены три наибольших средних модуля за 12 дат. Вне активного состава вес выпуска равен нулю. Поэтому частое участие может компенсировать меньший разовый вклад. Так, выпуск {best[1]["security_id"][6:]} присутствовал на всех датах, а {best[0]["security_id"][6:]} только на трех

### Где заканчивается устойчивость результата

Пусть $z_s$ обозначает разницу логарифмов в одном сценарии в базисных пунктах. После его удаления из обеих моделей разница равна $(60\\Delta g-z_s)/59$. Для смены знака вклад удаленной строки должен иметь тот же знак, что и исходная разница, и превышать ее по модулю более чем в 60 раз. При равенстве оценки совпадут

Знак сохранился во всех 720 случаях при каждом способе интерполяции. Ближе всего к нулю подошла оценка на {day(near["signal"])} при исключении интервала с {day(near["entry"])} по {day(near["exit"])}. Разница по этой строке составила {fmt(near["row_growth_gap_bp"])} б.п. при пороге равенства {fmt(60 * D(jan["growth_bp"]))} б.п. В оставшихся 59 сценариях разница равна {fmt(near["growth_bp"], 4)} б.п. Округление произведения и суммы за один шаг изменяло полную разницу менее чем на $10^{{-14}}$ б.п.

Вклады отдельных акций менее устойчивы. На {len(counts["variable_top"])} датах менялся выпуск с крупнейшим по модулю вкладом. Всего таких замен было {counts["changed_top"]} из 720. Для сигнала 31 марта исходный лидер сохранил первое место {mar["top_kept"]} раз из 60. Среди 192 пар «дата и выпуск» нашлось {counts["unstable_assets"]}, для которых хотя бы одно исключение изменило знак вклада

Это сравнение ожиданий на данных разработки при фиксированных долях. Даты используют пересекающиеся исторические окна. Частота более высокой оценки не измеряет точность прогноза. У каждой даты свой начальный капитал, поэтому эти ожидания нельзя складывать в реализованный годовой результат или переносить на счет с целыми лотами
"""
