"""Объяснение сохраненной цели на одном сигнале, без следующего закрытия"""

from datetime import date
from math import fsum, isfinite, log

METHODS = {
    "H": "Исторический Келли",
    "B": "Келли с бустингом",
    "M": "Календарный Марковиц",
    "E": "Равные доли",
}
FIELDS = ("momentum_21", "volatility_21_annualized", "relative_volume_20", "atr_14_pct")
LEVELS = (.01, .05, .10, .25, .50, .75, .90, .95, .99)
FILTER = (
    "J16. Участники индекса на сигнале с ключом, полным набором из 11 полей и "
    "положительной волатильностью за 21 и 63 сессии. Порядок по возрастанию "
    "63-сессионной волатильности, затем по метке. Кандидат пропускается, если "
    "с ним осталось бы меньше 36 общих прошлых месяцев. Максимум 16 выпусков. "
    "Общий допуск всех четырех методов требует хотя бы восьми выпусков и хотя "
    "бы 36 из 60 месяцев с 60 пригодными примерами B в каждом"
)
OBJECTIVE = {
    "H": "Средний логарифм множителя портфеля по историческим квантилям",
    "B": "Средний логарифм множителя портфеля по сохраненным квантилям бустинга",
    "M": "Среднее изменение портфеля за вычетом 1,5 дисперсии на сценариях H",
    "E": "Равное распределение 80% капитала после комиссии, максимум 10% на выпуск",
}


def require(ok, code):
    if not ok:
        raise ValueError(code)


def failures(size, common, good):
    """При пустом J16 число общих наблюдений не задает вторую причину"""
    return dict(small=size < 8, short=bool(size) and common < 36, training=good < 36)


def _reason(size, common, good):
    why = failures(size, common, good)
    reasons = []
    if why["small"]:
        reasons.append(f"J16 содержит {size} из требуемых 8 выпусков")
    if why["short"]:
        reasons.append(f"у непустого J16 общих месяцев {common} из требуемых 36")
    if why["training"]:
        reasons.append(f"для B месяцев с 60 примерами {good} из требуемых 36")
    return ", ".join(reasons) if reasons else "Общие условия допуска выполнены"


def month(day):
    d = date.fromisoformat(day)
    return 12 * d.year + d.month - 1


def ym(index):
    year, m = divmod(index, 12)
    return f"{year:04d}-{m+1:02d}"


def window(day, dates, common):
    """Даты в dates обозначают окончания полных прошлых интервалов"""
    t = month(day)
    ids = [month(d) for d in dates]
    if len(dates):
        require(len(dates) == common and ids == sorted(set(ids))
                and t-60 <= ids[0] and ids[-1] < t, "PAST_WINDOW")
    return dict(intervals=60, first_start_month=ym(t-61), first_end_month=ym(t-60),
                last_end_month=ym(t-1), common=common, used_ends=list(dates),
                basis="Окончания строго до сигнала. В списке только даты совместной матрицы")


def _matrix(job, nodes, book, x, capital):
    from r133 import feed
    import numpy as np

    n = len(x)
    q = np.asarray(nodes if book == "B" else feed.historical(job), dtype=float)
    require(q.shape == (n, 9) and np.isfinite(q).all(), "NODES")
    r = feed.scenarios(job, q)
    require(r.shape == (job["common"], n), "SCENARIO_SHAPE")
    gross = capital + r @ np.asarray(x)
    require(np.isfinite(gross).all() and gross.min() > 0, "SCENARIO_CAPITAL")
    score = (float(gross.mean() - 1 - 1.5 * gross.var()) if book == "M"
             else fsum(log(v) for v in gross) / len(gross))
    forecast = dict(source="B" if book == "B" else "H", levels=list(LEVELS),
                    rule="Средние ранги в общих месяцах, интерполяция по отсортированным "
                         "узлам с историческими краями, нижняя граница изменения -100%",
                    units="Простые изменения в долях, по порядку used_ends, строки равновероятны",
                    criterion_at_target=score,
                    mean_net_change=float(gross.mean()-1), minimum_multiplier=float(gross.min()))
    columns = []
    for i, series in enumerate(r.T):
        columns.append(dict(raw_nodes=q[i].tolist(), sorted_nodes=sorted(q[i].tolist()),
                            scenarios=series.tolist(), mean=float(series.mean()),
                            sd=float(series.std()), mean_times_x=float(series.mean()*x[i])))
    return forecast, columns


def describe(job, order, nodes, book):
    """Вернуть публичное объяснение и отдельную локальную расшифровку по меткам"""
    require(book in METHODS, "BOOK")
    size, good, common = job["size"], job["good"], job["common"]
    require(all(type(i) is int for i in (size, good, common)) and
            0 <= size <= 16 and 0 <= good <= 60 and 0 <= common <= 60, "COUNTS")
    ready = job["ready"]
    require(type(ready) is bool and ready == (not any(failures(size, common, good).values())),
            "ADMISSION")
    keys = tuple(job["keys"])
    x = tuple(float(v) for v in order["x"])
    require(len(keys) == len(x) == (size if ready else 0)
            and all(isinstance(k, str) and k for k in keys)
            and len(set(keys)) == len(keys), "KEYS")
    public: dict = dict(ready=ready, size=size, good=good, common=common, eligible=len(keys),
                  positive=sum(v > 0 for v in x), method=METHODS[book],
                  reason=_reason(size, common, good))
    private: dict = dict(day=job["day"], book=book, selection=FILTER, candidates=size,
                   good_months=good, window=window(job["day"], job["dates"] if ready else (), common),
                   items=[])
    if not ready:
        private.update(action="Деньги по общему правилу. Может потребоваться платный "
                              "выход из прежних позиций", reason=public["reason"])
        return dict(public=public, private=private)

    capital = 1 - float(order["fee"])
    require(0 < capital <= 1 and all(0 <= z <= .1 * capital + 1e-10 for z in x)
            and fsum(x) <= .8 * capital + 1e-10, "TARGETS")
    require(len(job["dates"]) == common and len(job["features"]) == size, "INPUT_SIZE")
    private.update(objective=OBJECTIVE[book], fee_fraction=float(order["fee"]),
                   weights="x от капитала до затрат, y после комиссии. До 80% суммарно "
                           "и 10% на бумагу после комиссии, 0,03% с обеих сторон оборота",
                   explanation="Цели взяты из сохраненного решения. Прогноз выпуска "
                               "рассматривается вместе с остальными сценариями и затратами. "
                               "Произведение x на среднее не объясняет причин выбора доли",
                   cash_after_cost=1-fsum(x)/capital)
    if book == "E":
        private["forecast"] = dict(source="NONE", rule="Прогноз для назначения равных долей не нужен")
        columns = [{} for _ in keys]
    else:
        private["forecast"], columns = _matrix(job, nodes, book, x, capital)
    for i, (key, weight, row, column) in enumerate(zip(keys, x, job["features"], columns, strict=True)):
        values = [float(v) for v in row]
        require(len(values) == 4 and all(map(isfinite, values)) and values[1] > 0, "FEATURES")
        private["items"].append(dict(key=key, j16=i+1, inputs_b=dict(zip(FIELDS, values)),
                                     x=weight, y=weight/capital,
                                     target="Положительная доля" if weight > 0 else "Нулевая цель",
                                     **column))
    return dict(public=public, private=private)
