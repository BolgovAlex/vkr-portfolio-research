"""Порог и защита средних, включая разности с соседними оценками"""

from math import fsum

from r143 import feed
from r143.results.astra.api import _gain


def decision(values):
    if values["upper"] < feed.DELTA:
        return "EXCLUDED"
    if values["endpoint"] >= feed.DELTA:
        return "REACHED_AT_ENDPOINT"
    return "UNKNOWN"


def support(values):
    return sum(abs(x) > feed.EPS for x in values)


def safe(columns, public):
    # Две записи одной границы проверяем по отдельности, публикуем одно число
    for series in columns:
        if support(series) < 5:
            return False
        for other in public:
            for sign in (-1, 1):
                diff = [u + sign * v for u, v in zip(series, other, strict=True)]
                if support(diff) < 5 and any(diff):
                    return False
    return True


def nearby(rows):
    # Вклады в контрасты общего плана используются здесь только для проверки публикации
    pairs = (("hist", "base"), ("full", "base"), ("hist", "equal"),
             ("equal", "base"), ("dust_hist", "dust_equal"), ("dust_hist", "base"))
    return [[_gain(r["g"][a], r["g"][b]) for r in rows] for a, b in pairs]


def upper_terms(values, terms):
    lo, hi, end = (values[key] for key in ("tangent0", "tangent1", "endpoint"))
    if lo <= 0:
        return [[0.0] * len(terms["endpoint"])]
    if hi >= 0:
        return [terms["endpoint"]]
    # Только разложение двух одинаковых высот для контроля раскрытия
    return [
        [d * ((end - hi) / (lo - hi)) for d in terms["tangent0"]],
        [g + d * ((end - lo) / (lo - hi))
         for g, d in zip(terms["endpoint"], terms["tangent1"], strict=True)],
    ]


def public_bounds(rows, calculations):
    prior = nearby(rows)
    out = []
    for arm, (values, terms) in calculations.items():
        d0, d1 = values["tangent0"], values["tangent1"]
        method = "BASE" if d0 <= 0 else "ENDPOINT" if d1 >= 0 else "INTERSECTION"
        row: dict = dict(arm=arm, months=len(rows), bound_case=method,
                   first_excludes=int(max(0, d0) < feed.DELTA), decision=decision(values))
        for key in ("endpoint", "upper", "tangent0", "tangent1"):
            columns = upper_terms(values, terms) if key == "upper" else [terms[key]]
            feed.require(all(abs(fsum(v) / len(v) - values[key]) <= feed.EPS for v in columns),
                         "Вклады в границу")
            shown = safe(columns, prior)
            row[key + "_support"] = min(map(support, columns))
            row[key + "_status"] = "OK" if shown else "SUPPRESSED"
            row[key + "_log_bp"] = round(10000 * values[key], 7) if shown else None
            if shown:
                prior.extend(columns)
        out.append(row)
    return out


def section(data):
    scope = data["scope"]
    cases = data["bounds"]
    title = "### Можно ли достичь порога за счет постоянной доли переноса"
    if not all(row["bound_case"] == "ENDPOINT" and row["first_excludes"]
               and all(row[k + "_status"] == "OK"
                       for k in ("endpoint", "upper", "tangent0", "tangent1")) for row in cases):
        return title + "\n\nРешения о пороге и статусы доступности итогов приведены в bounds.csv"
    hist, full = cases

    def num(value):
        return f"{value:.4f}".replace(".", ",")

    lines = []
    for label, row in (("Одинаковый объем (hist)", hist), ("Максимальный объем (full)", full)):
        columns = [num(row[k + "_log_bp"]) for k in ("tangent0", "tangent1", "upper")]
        lines.append("| " + " | ".join([label, *columns]) + " |")
    table = "\n".join(lines)
    return f"""{title}

На данных разработки США для Келли с бустингом (B) проверялось изменение уже намеченных сделок. Внутри покупок и отдельно внутри продаж часть суммы перераспределялась между бумагами, входящими в обе цели, в направлении пропорций исторического Келли (H). Ни одна сделка не меняла сторону. Суммы покупок и продаж сохранились, поэтому при комиссии 3 б.п. на каждое направление сохранились и расходы

В основном варианте объем ограничивался суммой, доступной также для переноса к равным долям. Во втором варианте использовался весь доступный объем в направлении H. На каждом отрезке одна и та же доля переноса применялась ко всем {scope['months']} разовым сравнениям с исходным B. Из {scope['ready']} месяцев с выбором акций ненулевой общий перенос в основном варианте был возможен в {scope['matched']}, а порог 10⁻¹⁰ входящего капитала он превышал в {scope['material']}. Все месяцы без переноса остались в знаменателе

**Порог {num(data['delta_log_bp'])} логарифмических б.п. за месяц недостижим на обоих отрезках.** Уже касательная в нуле дает верхнюю оценку ниже порога. Производная среднего выигрыша не возрастает и остается положительной даже в конце каждого отрезка. Поэтому точная верхняя граница совпадает с выигрышем при полном применении соответствующей замены. В таблице приведены логарифмические базисные пункты за месяц, производные даны на единицу доли переноса

| Перенос к H | Производная в нуле | Производная в единице | Наибольший средний выигрыш относительно B |
|---|---:|---:|---:|
{table}

Снятие ограничения по объему переноса к равным долям не увеличило средний выигрыш. Оценка относится к фиксированному B за период с конца декабря 1996 года по июнь 2019 года. Каждый следующий месяц начинался с прежнего состояния B. Результат не определяет преимущество H перед переносом к равным долям и не измеряет доходность самостоятельной стратегии"""
