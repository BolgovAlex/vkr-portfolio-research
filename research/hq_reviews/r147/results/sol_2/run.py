"""Открытые сводки R147 по завершенным месячным переходам"""

from collections import Counter
from copy import deepcopy
import csv
from fractions import Fraction as Q
import json
from math import fsum, log
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import EPS, ZERO, _case, _log_gap, _movement
from release import Release, supported


BOOKS = ("H", "B", "M")
WINDOWS = ("ALL", "READY")
STATES = ("FULL", "CUT", "STOP")
UNITS = ("log_gap_bp", "downside_gap_bp", "simple_gap_bp", "exposure_bp", "composition_bp", "costs_bp")
OLD_FEE = Q(3, 10_000)
FEE = Q(1, 1000)


def _cost(q, row, fee):
    turn = row["e"] + sum((abs(goal - held) for goal, held in zip(q, row["c"], strict=True)), ZERO)
    return fee * turn


def _prior(row, case):
    # Ранее опубликованные уровни номиналов и эффекты луча относительно cap
    q_cap = row["a"]
    raw_move = _movement(row["x"], row["r"])
    cap_move = _movement(q_cap, row["r"])
    if raw_move is None or cap_move is None:
        return None
    raw_factor = 1 - _cost(row["x"], row, OLD_FEE) + raw_move
    cap_fee = _cost(q_cap, row, FEE)
    cap_factor = 1 - cap_fee + cap_move
    if min(raw_factor, cap_factor) <= 0:
        raise ValueError("Исходное закрытие")
    return dict(
        raw_log=log(float(raw_factor)),
        raw_stock=sum(row["x"], ZERO),
        cap_stock=sum(q_cap, ZERO),
        ray_stock=case.ray.stock,
        clip_stock=case.clip.stock,
        significant_volume=(case.clip.stock - case.ray.stock if case.clip.stock - case.ray.stock > EPS else ZERO),
        r146_log=_log_gap(case.ray.factor, cap_factor),
        r146_downside=max(ZERO, 1 - case.ray.factor) - max(ZERO, 1 - cap_factor),
        r146_positions=case.ray.movement - cap_move,
        r146_costs=cap_fee - case.ray.cost,
    )


def measure(row, growth):
    case = _case(row)
    result = dict(day=row["day"], end=row["end"], ready=row["ready"], status=row["status"],
                  comparison=None, volume=None, simple=None, zero_ray=False, prior=None)
    if case.clip is None:
        return result

    for key in ("clip", "ray"):
        close = getattr(case, key)
        if abs(float(close.factor) - growth(row[key], row)) > float(EPS):
            raise ValueError("Сверка с общим закрытием")
    pct = case.clip.factor - case.ray.factor
    result.update(
        volume=case.clip.stock - case.ray.stock, simple=pct,
        zero_ray=case.ray.stock == 0 and case.clip.stock > 0,
        prior=_prior(row, case),
        comparison=dict(
            log_gap_bp=_log_gap(case.clip.factor, case.ray.factor),
            downside_gap_bp=max(ZERO, 1 - case.clip.factor) - max(ZERO, 1 - case.ray.factor),
            simple_gap_bp=pct, exposure_bp=case.exposure, composition_bp=case.composition, costs_bp=case.costs,
        ),
    )
    return result


def _prior_vectors(books):
    keys = ("raw_stock", "cap_stock", "ray_stock", "clip_stock", "significant_volume",
            "r146_log", "r146_downside", "r146_positions", "r146_costs")
    yield [1] * len(books["H"])
    for rows in books.values():
        for key in keys:
            yield [row["prior"][key] if row["prior"] else ZERO for row in rows]
            if key == "significant_volume":
                yield [row["prior"][key] if row["prior"] and row["ready"] else ZERO for row in rows]
        for year in dict.fromkeys(str(row["end"])[:4] for row in rows):
            yield [row["prior"]["raw_log"] if row["prior"] and str(row["end"])[:4] == year else ZERO
                   for row in rows]


def partition(rows, scope):
    keep = [scope == "ALL" or row["ready"] for row in rows]
    selected = [row for row, use in zip(rows, keep, strict=True) if use]
    counts = Counter(row["status"] for row in selected)
    priced = [row for row in selected if row["comparison"] is not None]
    volume_events = [row for row in priced if row["volume"] > EPS]
    win = sum(row["simple"] > 0 for row in volume_events)
    lose = sum(row["simple"] < 0 for row in volume_events)
    stated = dict(
        months=len(selected), full=counts["FULL"], cut=counts["CUT"], stop=counts["STOP"],
        paired=len(priced), unknown_close=len(selected) - counts["STOP"] - len(priced),
        positive=sum(row["simple"] > 0 for row in priced),
        negative=sum(row["simple"] < 0 for row in priced),
        zero=sum(row["simple"] == 0 for row in priced),
        volume_gains=len(volume_events), volume_growth_win=win, volume_growth_loss=lose,
        volume_growth_zero=len(volume_events) - win - lose,
        growth_win_pct_of_volume_events=round(100 * win / len(volume_events), 6) if volume_events else None,
        zero_ray_nonzero_clip=sum(row["zero_ray"] for row in priced),
    )
    vectors = {
        key: [row["comparison"][key] if use and row["comparison"] is not None else ZERO
              for row, use in zip(rows, keep, strict=True)]
        for key in UNITS
    }

    def extra(use, row, positive):
        if not use or row["volume"] is None or row["volume"] <= EPS:
            return ZERO
        return row["volume"] if (row["simple"] > 0) == positive else ZERO

    vectors["volume_with_growth"] = [extra(use, row, True) for row, use in zip(rows, keep, strict=True)]
    vectors["volume_without_growth"] = [extra(use, row, False) for row, use in zip(rows, keep, strict=True)]
    if abs(fsum(vectors["simple_gap_bp"]) - fsum(fsum(vectors[key]) for key in
                                              ("exposure_bp", "composition_bp", "costs_bp"))) > float(EPS):
        raise ValueError("Сверка средних вкладов")
    return stated, vectors


def publish(books):
    active = [i for i, row in enumerate(books["H"]) if row["ready"]]
    release = Release(len(books["H"]), _prior_vectors(books), active)
    cells = {(book, scope): partition(books[book], scope) for book in BOOKS for scope in WINDOWS}
    outputs = {book: {} for book in BOOKS}
    for (book, scope), (counts, series) in cells.items():
        means = dict.fromkeys(UNITS)
        if not counts["unknown_close"]:
            for key in ("log_gap_bp", "downside_gap_bp"):
                means[key] = release.mean(series[key], counts["paired"], 10_000)
        outputs[book][scope] = dict(**counts, means=means, winning_volume_pct=None,
                                    status="OK" if means["log_gap_bp"] is not None else "UNKNOWN")
    for (book, scope), (counts, series) in cells.items():
        if counts["unknown_close"]:
            continue
        target = outputs[book][scope]
        group = ("simple_gap_bp", "exposure_bp", "composition_bp", "costs_bp")
        trial = deepcopy(release)
        numbers = {key: trial.mean(series[key], counts["paired"], 10_000) for key in group}
        if all(value is not None for value in numbers.values()):
            target["means"].update(numbers)
            release = trial
        gained, other = (series[key] for key in ("volume_with_growth", "volume_without_growth"))
        if supported(other) and release.allow(gained):
            ratio = sum(gained, ZERO) / (sum(gained, ZERO) + sum(other, ZERO))
            target["winning_volume_pct"] = round(100 * float(ratio), 6)
    return outputs


def summarize(rows, scope, growth):
    books = {book: [] for book in BOOKS}
    for row in rows:
        books[row["book"]].append(measure(row, growth))
    calendar = [(row["day"], row["end"], row["ready"]) for row in books["H"]]
    for book, data in books.items():
        if [(row["day"], row["end"], row["ready"]) for row in data] != calendar:
            raise ValueError("Несопоставимые календари")
        if Counter(item["status"] for item in data) != Counter(scope[book]):
            raise ValueError("Счетчики допуска")
    if len(calendar) != 270 or len({day for day, _, _ in calendar}) != 270 or sum(
        ready for _, _, ready in calendar
    ) != 205:
        raise ValueError("Границы строгой выборки")
    return dict(status="OK", annual_var="UNKNOWN", scope=scope, books=publish(books))


def figure(value, digits=3, signed=False):
    if value is None:
        return "UNKNOWN"
    rounded = round(value, digits) or 0
    return (f"{rounded:+.{digits}f}" if signed else f"{rounded:.{digits}f}").replace(".", ",")


def example():
    # Две вымышленные позиции, на входе только деньги, ближайшего срока еще нет
    remaining = Q("0.9173425")
    a = (Q("0.09"), Q("0.05"))
    clip = (Q("0.07"), a[1])
    ray_scale = (1 - remaining) / ((1 + FEE) * sum(a) - Q(3, 4) * (1 - FEE) * a[1])
    ray = tuple(ray_scale * x for x in a)
    r = (Q("0.20"), Q("-0.25"))
    return [(sum(q), 1 - FEE * sum(q) + _movement(q, r)) for q in (clip, ray)]


def section(result):
    if result["status"] != "OK":
        return f"# Потолок позиции и рост на следующем закрытии\n\n**{result['status']}** - {result['reason']}\n"

    text = [
        "# Потолок позиции и рост на следующем закрытии",
        "",
        "На 270 месячных переходах по каждой из книг США H, B и M сравниваются два готовых "
        "решения из одного входящего состояния. Срез ALL включает 65 денежных месяцев, "
        "а READY - 205 сигналов с допуском выбора бумаг. Для среднего берутся пары "
        "с двумя допустимыми планами и наблюдаемым закрытием. STOP учитывается отдельно",
        "",
        "| Книга | Срез | Пар | STOP | Лог-рост, б.п. | Потеря, б.п. | Простая доходность, б.п. | Сумма вложений, вклад | Состав, вклад | Расходы, вклад |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, windows in result["books"].items():
        for scope, item in windows.items():
            amounts = " | ".join(figure(item["means"][metric], signed=True) for metric in UNITS)
            text.append(f"| {book} | {scope} | {item['paired']} | {item['stop']} | {amounts} |")
    full = {book: windows["ALL"]["means"] for book, windows in result["books"].items()}
    if all(full[book]["log_gap_bp"] is not None and full[book]["downside_gap_bp"] is not None
           for book in BOOKS):
        growth = ", ".join(figure(full[book]["log_gap_bp"], signed=True) for book in BOOKS)
        loss = ", ".join(figure(full[book]["downside_gap_bp"], signed=True) for book in BOOKS)
        text.extend([
            "",
            f"За полный календарь лог-разрыв у H, B и M составил {growth} логарифмического "
            f"б.п. в месяц соответственно. Изменение средней потери составило {loss} "
            "простого б.п. в том же порядке",
        ])
    h = full["H"]
    if h["simple_gap_bp"] is not None:
        text.extend([
            "",
            f"У H дополнительная сумма вложений дала {figure(h['exposure_bp'], signed=True)} "
            f"простого б.п. Вклад перераспределения составил "
            f"{figure(h['composition_bp'], signed=True)}, вклад расходов - "
            f"{figure(h['costs_bp'], signed=True)}. Итоговый разрыв простой доходности "
            f"составил {figure(h['simple_gap_bp'], signed=True)} простого б.п.",
        ])
        text[-1] = text[-1].removesuffix(".")
    text.extend([
        "",
        "Все разности идут в направлении потолок минус пропорциональное сокращение. Потеря "
        "определяется по max(0, 1 − G). Три вклада выражены в простых б.п. входящего капитала. "
        "Промежуточный набор сохраняет пропорции ray и получает суммарный номинал clip. "
        "Переход от ray к этому набору измеряет вклад суммы, а переход от набора к clip - "
        "вклад состава. Расходы берутся только у двух готовых планов. При нулевой сумме ray "
        "промежуточный набор равен нулю, поэтому вклад акций относится к составу",
        "",
        "| Книга | Срез | Рост выше | Рост ниже | Равенство | Номинал выше | Из них рост выше | Доля случаев, % | Доля добавленного номинала, % |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for book, windows in result["books"].items():
        for scope, item in windows.items():
            text.append(f"| {book} | {scope} | {item['positive']} | {item['negative']} | {item['zero']} | "
                        f"{item['volume_gains']} | {item['volume_growth_win']} | "
                        f"{figure(item['growth_win_pct_of_volume_events'], 2)} | "
                        f"{figure(item['winning_volume_pct'], 2)} |")
    static, proportional = example()
    text.extend([
        "",
        "Прирост номинала считается при превышении 10⁻¹⁰ входящего капитала. Знак роста "
        "берется до округления. Последний столбец взвешивает случаи увеличения роста "
        "самим добавленным номиналом",
    ])
    h_counts = result["books"]["H"]["ALL"]
    if h_counts["winning_volume_pct"] is not None:
        text.extend([
            "",
            f"У H рост выигрывал в {h_counts['volume_growth_win']} из "
            f"{h_counts['volume_gains']} месяцев с дополнительными вложениями. "
            f"На эти месяцы пришлось {figure(h_counts['winning_volume_pct'], 2)}% "
            "всего дополнительного номинала H",
        ])
    text.extend([
        "",
        f"Вымышленный пример. Цели двух бумаг равны 9% и 5% капитала, требование после "
        f"выхода - 91,73425%. Потолок 7% сохраняет {figure(100 * float(static[0]))}% в акциях. "
        f"При большей сумме остаток после потери крупнейшей бумаги ограничен второй целью "
        f"в 5%, а денежная доля падает. Пропорциональное решение сохраняет "
        f"{figure(100 * float(proportional[0]))}%. При изменениях бумаг +20% и −25% "
        f"множители двух планов равны {figure(float(static[1]), 6)} и "
        f"{figure(float(proportional[1]), 6)} соответственно",
        "",
        "UNKNOWN отмечает отсутствующую или подавленную оценку. Проверка относится к разовым "
        "пробам на сохраненных состояниях и тарифу 10 б.п. на сторону. Годовой VaR остается UNKNOWN",
    ])
    return "\n".join(text) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                     encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    if result["status"] != "OK":
        return
    records = []
    for book, windows in result["books"].items():
        for scope, item in windows.items():
            record = dict(book=book, scope=scope, **item)
            record.update(record.pop("means"))
            records.append({k: "UNKNOWN" if v is None else v for k, v in record.items()})
    with (out / "growth.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def main(root, out, data):
    out.mkdir()
    sys.path.insert(0, str(root / "research" / "hq_reviews"))
    scope = {book: dict.fromkeys(STATES) for book in BOOKS}
    try:
        from r147 import feed

        rows = tuple(feed.walk(data))
        scope = feed.scope(rows)
        report = summarize(rows, scope, feed.growth)
    except FileNotFoundError:
        report = dict(status="UNKNOWN", scope=scope, reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        report = dict(status="STOP", scope=scope,
                      reason="Нарушена структура, оценка закрытия или допустимость плана")
    write(out, report)
    print(report["status"])
    return int(report["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
