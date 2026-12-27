"""Фрагмент рукописи по относительному движению и полосе"""

from fractions import Fraction


def number(value, digits=2, signed=False):
    sign = "+" if signed else ""
    return format(Fraction(value), f"{sign}_.{digits}f").replace("_", " ").replace(".", ",")


def percent(value):
    return number(100 * value) + "%"


def table(header, rows):
    return "\n".join("| " + " | ".join(row) + " |" for row in [header, ["---"] * len(header), *rows])


def section(receipt, output):
    title = "# Полоса 5% между сигналом и следующим закрытием"
    if receipt["status"] != "OK":
        issue = receipt["issues"][0]
        return f'{title}\n\n{receipt["status"]} по ключу {issue["key"]}. {issue["reason"]}\n'

    labels = {"source": "Исходная", "0": "Режим 0", "1": "Режим 1", "2": "Режим 2"}
    profiles = {(r["regime"], r["activity"]): r for r in output["bands"] if r["scope"] == "ALL_WINDOWS"}
    counts = table(
        ["Шкала", "Ниже / внутри / выше", "Доля по ключам", "Доля по сигналам",
         "Активные за полосой", "Внеактивные за полосой"],
        [[name, "/".join(str(profiles[mode, "ALL"][k]) for k in ("below", "inside", "above")),
          percent(profiles[mode, "ALL"]["outside_key_fraction"]), percent(profiles[mode, "ALL"]["outside_equal_signal_fraction"]),
          *(f'{profiles[mode, activity]["outside"]}/{profiles[mode, activity]["common_pairs"]}' for activity in ("ACTIVE", "INACTIVE"))]
         for mode, name in labels.items()]
    )
    scenario_profiles = [(labels[mode], profiles[mode, "ALL"]) for mode in ("0", "1", "2")]
    transitions = table(
        ["Режим", "Смена полосы из-за шкалы", "Выходы / возвраты", "Смена после округления", "Только округление",
         "Итоговых смен"],
        [[name, str(row["scale_changed_keys"]), f'{row["scale_went_out"]}/{row["scale_went_inside"]}',
          str(row["rounding_changed_keys"]), str(row["rounding_only_changes"]), str(row["total_changed_keys"])]
         for name, row in scenario_profiles]
    )
    base_inactive, mode_inactive = (profiles[m, "INACTIVE"] for m in ("source", "0"))
    rounded = min((row for row in output["frontiers"] if row["series"] == "ROUNDED"), key=lambda row: row["distance_bp"])
    continuous = min((row for row in output["frontiers"] if row["series"] == "CONTINUOUS"), key=lambda row: row["distance_bp"])
    missing = receipt["unknown_keys"][0]
    return f"""{title}

На {receipt['signals']} сигналах сопоставлено {receipt['common_pairs']} из {receipt['expected_pairs']} ключей в каждой из четырех шкал. Это пары отметок одного выпуска на сигнале и ближайшей сессии, в пределах календаря {receipt['start']} - {receipt['end']}. Ключ {missing['security_id']} на {missing['signal']} остается UNKNOWN в обеих фазах. Одни и те же ключи использованы для всех знаменателей частоты

## От исходного движения к относительной цене режима

Пусть $p_0,p_1$ - исходные цены, $s_0,s_1$ - коэффициенты их дат, $q_0,q_1$ - цены режима после округления до целых центов. Тогда $a=p_1/p_0$ задает исходное движение, $k=s_1/s_0$ задает изменение шкалы между датами. Непрерывное отношение равно $ak$, опубликованное отношение $r=q_1/q_0$ раскладывается как $a\\,k\\,[r/(ak)]$. В б.п. вклады шкалы и округления равны $10^4(ak-a)$ и $10^4(r-ak)$ соответственно и относятся к движению между закрытиями

Изменение $d=10^4(r-1)$ внутри полосы при $-500\\leq d\\leq500$. Оба края включены. Запасы к нижней и верхней границам равны $d+500$ и $500-d$. В вымышленном примере из example.json цены 2 000 и 1 900 центов дают ровно -500 б.п., запас до нижней границы 0, статус INSIDE

## Частота выхода на общих ключах

Вес по ключам равен доле выходов среди всех сопоставимых пар. При равном весе сигналов сначала считаем долю внутри сигнала, затем среднее по сигналам с ненулевым числом сопоставимых ключей. Для внеактивных таких сигналов {base_inactive['signals_in_rate']}, поскольку на первом сигнале эта группа пуста

{counts}

У внеактивных ключей режима 0 частота по ключам выросла с {percent(base_inactive['outside_key_fraction'])} до {percent(mode_inactive['outside_key_fraction'])}. При равном весе сигналов она снизилась с {percent(base_inactive['outside_equal_signal_fraction'])} до {percent(mode_inactive['outside_equal_signal_fraction'])}. Число внеактивных выпусков различается по месяцам, поэтому выбор веса меняет вывод для этой группы

{transitions}

В столбце смен от шкалы сравниваются исходная и непрерывная полосы, затем непрерывная и округленная. Случай «только округление» требует совпадения исходной полосы с непрерывной и последующей смены после округления. Таких ключей нет. В режиме 0 округление один раз отменило пересечение от шкалы. В bands.csv даны все 12 окон и обе группы активности. В pairs.csv сохранены относительные множители, отдельные знаки движения и переходы по каждому ключу

## Граница для отношения шкал

При положительном $a$ непрерывная цена остается в полосе ровно при $k\\in[19/(20a),21/(20a)]$. В ближайшем к порогу случае после округления, режим {rounded['regime']}, сигнал {rounded['signal']}, {rounded['security_id']}, изменение {number(rounded['change_bp'], 3, signed=True)} б.п. Непрерывное изменение {number(rounded['continuous_bp'], 3, signed=True)} б.п. находится за нижней границей. После округления запас до нее {number(rounded['signed_buffer_bp'], 3)} б.п. Для этого же ключа $k$ равно {number(rounded['scale_ratio'], 8)}, а интервал непрерывной устойчивости идет от {number(rounded['continuous_scale_min'], 8)} до {number(rounded['continuous_scale_max'], 8)} включительно. Отображаемые коэффициенты округлены, точные дроби сохранены в frontiers.csv

Ближайшее расстояние в непрерывном сравнении {number(continuous['distance_bp'], 3)} б.п. у {continuous['security_id']} на {continuous['signal']} в режиме {continuous['regime']}. Отбор ближайших выполнен по модулю расстояния до любого края, проверка принадлежности к полосе выполнена до округления отчета

## Доступность во времени

На первых двух сигналах проверены {receipt['prefix_checks']} комбинаций шкалы и границы. В префиксе до самого сигнала парная операция возвращает UNKNOWN. После следующего закрытия результаты совпадают с полной таблицей. Подмена исключенного хвоста сохраняет ответы из обрезанного входа. Годовые частоты рассчитаны по всем 12 окнам. Версия поправки индекса на историческую дату остается UNKNOWN

Статус поля band описывает движение между двумя отметками. Наличие заявки, ее сторона, исполнение и рыночное проскальзывание остаются UNKNOWN. Применение цен к счету NOT_GRANTED, торговый расчет STOP
"""
