"""Публикация сводных оценок с защитой разностей и границ интервалов"""

from math import isclose, log

import numpy as np

from r144.results.astra.api import _BP, _mean
from r144.feed import EPS


class Release:
    def __init__(self):
        self.estimates = []
        self.intervals = []
        self._shown = {1: [], 2: []}

    def controls(self, rows, switched_gain):
        # Соседние итоги сравнения действий могут появиться в общей главе
        mix_b = np.array([r["choice"]["mix"] == "B" for r in rows])
        d = np.array([r["d"] for r in rows]) * _BP
        selected = np.where(mix_b, d, 0.0)
        self._shown[1].extend([selected, selected - d])
        for direction in (mix_b, ~mix_b):
            self._shown[1].append(np.where(direction, switched_gain, 0.0))
        for control in ("B", "fee"):
            b = np.array([r["choice"][control] == "B" for r in rows])
            self._shown[1].append(selected - np.where(b, d, 0.0))
        against_m = [(log(r["g"][r["choice"]["mix"]]) - log(r["g"]["M"])) * _BP
                     for r in rows]
        self._shown[1].append(np.array(against_m))

    def _value(self, data, power, constant=0.0):
        # Вклад месяца хранится до деления на общий знаменатель
        cutoff = EPS * _BP**power
        support = int(np.count_nonzero(np.abs(data) > cutoff))
        if support < 5:
            return None, support, "SUPPRESSED"
        for other in self._shown[power]:
            for residual in (other - data, other + data):
                if np.any(residual) and np.count_nonzero(abs(residual) > cutoff) < 5:
                    return None, support, "SUPPRESSED"
        self._shown[power].append(data)
        return round(_mean(data) + constant, 9), support, "OK"

    def add(self, key, data, power, constant=0.0):
        mean, support, status = self._value(data, power, constant)
        self.estimates.append(dict(measure=key, unit="log_bp" if power == 1 else "log_bp_squared",
                                   mean=mean, support=support, status=status))

    def interval(self, key, power, length, limits, evidence):
        row: dict = dict(measure=key, unit="log_bp" if power == 1 else "log_bp_squared", block=length)
        for side, limit, terms in zip(("low", "high"), limits, evidence, strict=True):
            if not isclose(limit, _mean(terms), rel_tol=1e-11, abs_tol=1e-8):
                raise ValueError("Разложение процентиля")
            value, support, status = self._value(terms, power)
            row[side] = round(limit, 9) if value is not None else None
            row[side + "_support"] = support
            row[side + "_status"] = status
        if row["low"] is None or row["high"] is None:
            row["sign"] = "UNKNOWN"
        else:
            row["sign"] = "NEGATIVE" if limits[1] < 0 else "POSITIVE" if limits[0] > 0 else "UNCLEAR"
        self.intervals.append(row)


def protect_oracle(result):
    # Разность двух потерь к одному лучшему исходу восстанавливает эффект переключений
    scope = result["scope"]
    minority = min(scope["mix_B"], scope["months"] - scope["mix_B"])
    if 0 < minority < 5:
        for record in result["estimates"]:
            if record["measure"] in ("wrong_H", "wrong_B", "regret", "slack"):
                record.update(mean=None, status="SUPPRESSED")
    return result

def section(result):
    est = {r["measure"]: r["mean"] for r in result["estimates"]}
    main = {r["measure"]: r for r in result["intervals"] if r["block"] == 6}
    scope, counts = result["scope"], result["counts"]
    title = "### Помогает ли более точный прогноз выбрать структуру Келли"
    required = ["delta_H", "delta_fee", "delta_B", "component", "averaging"]
    required += [m + k for m in ("bias_", "mae_", "mse_") for k in ("H", "B", "mix", "fee")]
    if any(est[k] is None for k in required) or not est["mse_H"]:
        return title + "\n\nДоступные сводные оценки и статусы приведены в estimates.csv"

    def num(value, places=2):
        return f"{value:,.{places}f}".replace(",", " ").replace(".", ",")

    lines = []
    for key, name in (("H", "История H"), ("B", "Бустинг B"),
                      ("mix", "Смесь 1/2"), ("fee", "Только комиссия")):
        fields = [num(est[m + key]) for m in ("bias_", "mae_", "mse_")]
        lines.append("| " + " | ".join([name, *fields]) + " |")
    table = "\n".join(lines)
    intervals = []
    for key, name in (("delta_H", "H"), ("delta_fee", "Только комиссия"), ("delta_B", "B")):
        row = main[key]
        ci = "Скрыт" if row["sign"] == "UNKNOWN" else f"от {num(row['low'])} до {num(row['high'])}"
        intervals.append(f"| {name} | {num(est[key])} | {ci} |")
    paired = "\n".join(intervals)
    n = scope["months"]
    wrong = counts["wrong_H"] + counts["wrong_B"]
    cap = est["mae_mix"] + EPS * _BP
    cauchy = (est["mse_mix"] * wrong / n)**0.5 + EPS * _BP * counts["wrong_H"] / n
    reduction = -100 * est["delta_H"] / est["mse_H"]
    scores = [r for r in result["intervals"] if r["measure"].startswith("delta_")]
    if not (reduction > 0 and est["delta_fee"] < 0 and est["component"] < 0
            and all(r["sign"] == "UNCLEAR" for r in scores)
            and scope["H_B"] == 0 and 0 < scope["mix_B"] < 5
            and cap > cauchy):
        return f"{title}\n\n{table}\n\n{paired}\n\nЕдиницы и статусы приведены в сводных таблицах"
    return f"""{title}

На {n} месячных переходах США с конца декабря 1996 года по июнь 2019 года равновероятная смесь снизила средний квадрат ошибки прогноза относительно H на **{num(reduction, 3)}%**. Парный интервал включает ноль. В {n - scope['switches']} случаях из {n} смесь оставила прежний выбор. Ни устойчивое преимущество прогноза, ни практическая польза переключения не установлены

На каждом сигнале из одного состояния календарного Марковица M сравнивались две готовые структуры Келли - историческая H и основанная на бустинге B. Прогнозировалась разность их чистых логарифмических приростов B минус H с учетом комиссии 3 б.п. на каждую сторону оборота. Смесь усредняла два прогноза этой разности. В знаменатель вошли {scope['ready']} переходов с выбором акций и {n - scope['ready']} денежных переходов с нулевым разрывом

Смещение - средняя разность прогноза и фактического разрыва. Смещение и средняя абсолютная ошибка (MAE) даны в логарифмических б.п., средний квадрат ошибки (MSE) - в квадрате этой единицы

| Прогноз | Смещение | MAE | MSE |
|---|---:|---:|---:|
{table}

Противоположные смещения H и B почти погасили друг друга. В каждом месяце квадрат ошибки смеси равен полусумме квадратов ошибок H и B за вычетом четверти квадрата разности прогнозов. В среднем смесь снизила ошибку относительно этой полусуммы на {num(est['averaging'])}. Сама полусумма превысила MSE истории на {num(-est['component'])}. В итоге выигрыш относительно H составил {num(-est['delta_H'])}, а относительно прогноза по одним комиссиям - всего {num(-est['delta_fee'])}. Это не позволяет приписать улучшение информации о движении цен

| Контроль | MSE смеси минус MSE контроля | Парный 95% интервал |
|---|---:|---:|
{paired}

Для каждого контраста использованы 10 000 круговых выборок блоками по шесть месяцев. При длинах три и двенадцать месяцев все три интервала также включали ноль

#### Почему точность и выбор расходятся

При прогнозе выше 10⁻¹⁰ в натуральных логарифмах выбиралась B, иначе H. Выбор по прогнозу H совпал с постоянным H на всех переходах. Число переключений составило {scope['switches']}, из них с выигрышем - {counts['better']}, с потерей - {counts['worse']}. По числу удачных замен нельзя установить размер выигрыша. Для публикации среднего выигрыша и его интервала нужны хотя бы пять разных месяцев с ненулевым вкладом

В {counts['wrong_H']} случаях смесь выбрала H при лучшем результате B. Обратных ошибок - {counts['wrong_B']}. Еще в {counts['tied_outcome']} случаях исходы совпали

Потеря измеряется относительно лучшей из двух структур по уже известному исходу. При ошибочном выборе расстояние от фактического разрыва до нуля не превышает абсолютную ошибку прогноза плюс допуск ничьей. Для среднего это дает верхнюю оценку около {num(cap, 4)} логарифмических б.п. в месяц. Поскольку при правильном выборе потерь нет, неравенство Коши для {wrong} ошибок выбора и общей MSE снижает эту оценку до {num(cauchy, 4)}. Следовательно, первая граница завышает потерю как минимум на {num(int((cap - cauchy) * 100) / 100)} логарифмических б.п. Из точных сумм потерь и зазора можно было бы восстановить результат малой группы вычитанием соседних итогов, поэтому здесь приведены границы

Это разовые сравнения на данных разработки. На следующий сигнал поступало прежнее состояние M. Доходность самостоятельной стратегии и реальная доступность выручки остаются неизвестными"""
