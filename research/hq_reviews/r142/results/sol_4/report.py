"""Раздел главы на основе открытых агрегатов"""

from r142.results.sol_4.api import PRESENCE

GROUPS = {
    "only_x": "Только у кандидата", "only_y": "Только у контроля", "common": "У обоих",
    "more_x": "Больше у кандидата", "more_y": "Больше у контроля",
}
SIGNS = {-1: "-", 0: "0", 1: "+"}


def value(row, *, signed=True):
    pp = row["pp"]
    if pp is None:
        return f"скрыто, знак {SIGNS[row['sign']]}"
    if pp == 0 and row["sign"]:
        return f"знак {SIGNS[row['sign']]}, модуль <0,000001" if signed else "<0,000001"
    spec = "+.6f" if signed and row["sign"] else ".6f"
    return format(pp, spec).replace(".", ",")


def section(summary):
    title = "### Состав портфеля и разность ES95"
    if summary["status"] != "OK":
        return f"{title}\n\nРазложение UNKNOWN. Расчет остановлен с кодом {summary['reason']}\n"

    lookup = {(r["pair"], r["metric"]): r for r in summary["selection"]}
    leaders = summary["largest_direction"]
    leading = leaders["B-H"]
    x, y = (lookup["B-H", g] for g in ("more_x", "more_y"))
    introduction = (
        f"Для B относительно H вклад бумаг с большей долей у B равен {value(x)} п.п., "
        f"с большей долей у H - {value(y)} п.п."
    )
    if leading == "tie":
        introduction += " Оба вклада одинаковы по модулю"
    else:
        account = "B" if leading == "more_x" else "H"
        introduction += f" Крупнейший по модулю вклад связан с большей долей у {account}"

    presence = []
    direction = []
    for pair in leaders:
        for group in PRESENCE:
            net, gross = lookup[pair, group], lookup[pair, group + "_abs"]
            presence.append(
                f"| {pair} | {GROUPS[group]} | {value(net)} | {value(gross, signed=False)} "
                f"| {net['support_months']} / {gross['support_months']} |"
            )
        for group in ("more_x", "more_y"):
            net = lookup[pair, group]
            direction.append(
                f"| {pair} | {GROUPS[group]} | {value(net)} | {net['support_months']} |"
            )
    presence_table = "\n".join(presence)
    direction_table = "\n".join(direction)
    scope = summary["scope"]
    only_b, only_h, shared = (lookup["B-H", g] for g in PRESENCE)
    bh = f"В B-H вклады двух отдельных групп равны {value(only_b)} и {value(only_h)} п.п."
    if only_b["pp"] is not None and only_h["pp"] is not None:
        net = format(only_b["pp"] + only_h["pp"], "+.3f").replace(".", ",")
        bh += f" Их сумма равна {net} п.п."
    bh += (
        f" У общих бумаг вклад {value(shared)} п.п., "
        f"сумма модулей {value(lookup['B-H', 'common_abs'], signed=False)} п.п."
    )
    hm_gross = lookup["H-M", "only_x_abs"]
    rounding = (
        f" В H-M сумма модулей в группе «только у H» составляет {value(hm_gross, signed=False)} п.п. "
        f"при {hm_gross['support_months']} месяцах с ненулевыми вкладами до округления."
    )
    return f"""{title}

{introduction}

ES95 - средняя потеря в худших 5% годовых окон. Здесь вклад отвечает за часть разности ES95 кандидата и контроля при равновесном ориентире. Для бумаги берем разность долей «контроль минус кандидат», умножаем на доходность бумаги сверх среднего по допущенной корзине и на заданный месячный коэффициент k. Затем суммируем по бумагам и месяцам. Положительный вклад увеличивает разность потерь кандидата относительно контроля. Расчет охватывает {scope['months']} переходов и {scope['windows']} перекрывающихся годовых окон фиксированных счетов

| Пара | У кого есть бумага | Вклад, п.п. | Сумма модулей, п.п. | Ненулевые месяцы, вклад / модуль |
| --- | --- | ---: | ---: | ---: |
{presence_table}

Сумма модулей складывает абсолютные вклады каждой бумаги в каждом месяце, поэтому показывает масштаб встречных эффектов. {bh}{rounding}

Оба разбиения проверены по прямой сумме без группировки. Вклад состава вместе с общей долей акций и прямой комиссией сверен с разностью ES95 по собственным хвостам

| Пара | У кого доля больше | Вклад, п.п. | Ненулевые месяцы |
| --- | --- | ---: | ---: |
{direction_table}

Учет по наличию позиции чувствителен к точному нулю. Направленное разбиение использует положительную и отрицательную части разности долей. Обе части непрерывны, при равенстве долей вклад нулевой. Поддержка и знаки считаются по исходным месяцам до округления. При слабой поддержке оценки или ее восстанавливаемой разности остаются знак и счетчик

**Вымышленный пример.** Доля бумаги у кандидата 20%, у контроля 0%, доходность сверх ориентира 8%, коэффициент k равен 0,5. Бумага дает -0,8 п.п. в группе «только у кандидата». Если доля контроля составляет 0,001%, бумага попадает в группу «у обоих». В направленном разбиении она остается на стороне кандидата, ее вклад меняется всего на 0,00004 п.п.

Разложение относится к условному сравнению составов и весов на фиксированных счетах разработки. Суммы зависят от выбранного ориентира и принятого переноса на шкалу годовой потери. Фактическое исполнение и проскальзывание остаются UNKNOWN, подача STOP
"""
