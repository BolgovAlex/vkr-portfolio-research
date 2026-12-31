"""Один проход по номинальным кандидатам R139"""

from collections import Counter
import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import exposure, feed, marked
from publication import release, support


WINDOWS = ("strict", "late")
METRICS = {
    "requested": "Запрошено от входящего счета",
    "low": "Нижняя граница акций от входящего счета",
    "high": "Верхняя граница акций от входящего счета",
    "low_after": "Нижняя граница акций от капитала после затрат",
    "high_after": "Верхняя граница акций от капитала после затрат",
    "missing_at_low": "Недоступные цели при нижней границе акций",
    "missing_at_high": "Недоступные цели при верхней границе акций",
    "skipped": "Из них отмененные новые цели без цены",
    "constraints": "Потеря от ограничений до округления",
    "rounding": "Потеря от округления покрытой части",
}


class StudyStop(ValueError):
    """Причина остановки без сведений о конкретной строке"""


def verify(ok, reason):
    if not ok:
        raise StudyStop(reason)


def measure(s):
    """Точное разложение одного общего кандидата, включая отказанные"""
    out = exposure(s)
    known_w = feed.total(s["w"][i] for i in s["known"])
    covered_cap = feed.total(min(s["w"][i], feed.ONE * s["A0"]) for i in s["known"])
    limits = [covered_cap, s["K"], s["H"] + s["C"] / (1 + feed.BUY)]
    if s["cost_cap"] is not None:
        limits.append(s["H"] + s["cost_cap"])
    continuous = max(feed.Z, min(limits))

    diffs = tuple(v - s["k"][i] for i, v in zip(s["known"], marked(s), strict=True))
    buys = feed.total(max(feed.Z, d) for d in diffs)
    sales = s["e"] + feed.total(max(feed.Z, -d) for d in diffs)
    capital = 1 - feed.BUY * buys - feed.SELL * sales
    verify(capital > 0, "Неположительный капитал после расходов")
    out.update(
        low_after=out["low"] / capital,
        high_after=out["high"] / capital,
        missing_at_low=out["requested"] - known_w,
        missing_at_high=out["requested"] - known_w - s["X"],
        constraints=known_w - continuous,
        rounding=continuous - out["known_stock"],
    )
    verify(out["constraints"] >= 0 and out["rounding"] >= 0,
           "Покрытая часть расходится с непрерывной границей")
    for bound in ("low", "high"):
        verify(
            out["requested"] - out[bound] == out[f"missing_at_{bound}"] + out["constraints"] + out["rounding"],
            "Не сходится разложение запрошенного вложения",
        )
    return out


def mode_counts(s, measures, mode):
    eligible = mode == "lock" or (s["group"] == "complete") or (mode == "skip" and not s["held"])
    orders = feed.decide(s, mode)
    verify(eligible or orders is None, "Выдача при недостаточном покрытии цен")
    return {
        "n": 1,
        "eligible": int(eligible),
        "unknown_prices": int(not eligible),
        "stop_limits": int(eligible and orders is None),
        "empty": int(orders is not None and not any(orders)),
        "orders": int(orders is not None and any(orders)),
        "orders_with_unpriced_old": int(bool(s["held"]) and orders is not None and any(orders)),
        "skipped_new": int(eligible and measures["skipped"] > 0),
        "missing_old": int(eligible and bool(s["held"])),
        "lost_to_missing_at_low": int(eligible and measures["missing_at_low"] > 0),
        "lost_to_missing_at_high": int(eligible and measures["missing_at_high"] > 0),
        "negative_missing_at_high": int(eligible and measures["missing_at_high"] < 0),
        "lost_to_constraints": int(eligible and measures["constraints"] > 0),
        "lost_to_rounding": int(eligible and measures["rounding"] > 0),
        "only_frozen": int(eligible and measures["only_frozen"]),
        "only_frozen_nonempty_candidate": int(eligible and measures["only_frozen"] and any(s["delta"])),
    }


def as_pct(value):
    scale = 10 ** 6
    rounded = round(value * 100 * scale)
    whole, decimal = divmod(abs(rounded), scale)
    return f"{'-' if rounded < 0 else ''}{whole}.{decimal:06d}"


def averages(rows):
    """Единственные численные средние - по допущенным lock в строгом окне"""
    if not rows:
        return []
    groups = tuple(group for group, _ in rows)
    data = {key: tuple(value[key] for _, value in rows) for key in METRICS}
    complete = tuple(group == "complete" for group in groups)
    # На полном входе кандидат совпадает с safe R138. Учитываем эту опору при защите
    known = tuple(tuple(x if match else feed.Z for x, match in zip(data[key], complete, strict=True))
                  for key in ("requested", "low", "low_after"))
    related = tuple(tuple(a - b for a, b in zip(data[i], data[j], strict=True)) for i, j in (
        ("requested", "low"), ("requested", "high"), ("high", "low"),
        ("high_after", "low_after"), ("missing_at_low", "skipped"),
        ("missing_at_high", "skipped"),
    ))
    means = release(data, groups, known=known, related=related)
    return [dict(metric=key, n=len(rows), nonzero=support(data[key]),
                 mean_pct="WITHHELD" if means[key] is None else as_pct(means[key]))
            for key in METRICS]


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def section(coverage, amounts):
    strict = {r["mode"]: r for r in coverage if r["window"] == "strict"}
    lock, skip = strict["lock"], strict["skip"]
    mode_lines = []
    count_columns = ("mode", "eligible", "unknown_prices", "stop_limits", "empty", "orders",
                     "lost_to_missing_at_low", "lost_to_missing_at_high",
                     "lost_to_constraints", "lost_to_rounding")
    for mode in feed.MODES:
        mode_lines.append("| " + " | ".join(str(strict[mode][k]) for k in count_columns) + " |")
    amount_lines = []
    by_key = {r["metric"]: r["mean_pct"] for r in amounts}

    def ru(value):
        return value.replace(".", ",")

    def public(key):
        value = by_key[key]
        return "ограничено" if value == "WITHHELD" else ru(value)

    def rounded(key):
        return ru(f"{Decimal(by_key[key]):.2f}")

    for r in amounts:
        key = r["metric"]
        amount_lines.append(f"| {METRICS[key]} | {r['nonzero']} | {public(key)} |")

    findings = []
    if all(by_key[k] != "WITHHELD" for k in ("requested", "low", "high")):
        findings.append(
            f"В {lock['orders'] + lock['empty']} допущенных пробах средняя цель составляет "
            f"{rounded('requested')}%, а доля акций после условной сделки лежит в среднем "
            f"между {rounded('low')}% и {rounded('high')}% входящего капитала"
        )
    if all(by_key[k] != "WITHHELD" for k in ("low_after", "high_after")):
        findings.append(
            f"От капитала после затрат диапазон составляет от {rounded('low_after')}% до "
            f"{rounded('high_after')}%"
        )
    losses = ("constraints", "missing_at_high", "missing_at_low", "rounding")
    if all(by_key[k] != "WITHHELD" for k in losses):
        findings.append(
            f"Ограничения до округления уменьшили вложение на {rounded('constraints')} п.п. "
            f"входящего капитала, недоступные цены - на {rounded('missing_at_high')}-"
            f"{rounded('missing_at_low')} п.п., округление - на {rounded('rounding')} п.п."
        )
    exposure_text = ". ".join(findings).rstrip(".")

    return f"""# Вложение при неполном наборе цен

При замораживании старых позиций без цены lock допускает ненулевые заявки еще в {lock['orders_with_unpriced_old']} из {lock['missing_old']} таких случаев, сверх режима skip. Единственная причина отказа в {lock['only_frozen']} случаях из этой же группы - верхняя граница запроса по замороженной позиции. Эти кандидаты проходят кассу, оба процентных потолка и цели покрытых бумаг, у {lock['only_frozen_nonempty_candidate']} из них есть ненулевая заявка по известной цене

Для гарантии по замороженному выпуску нужно cᵢ ≤ wᵢ, поскольку при допустимом округлении его неизвестная стоимость может достигать cᵢ. Сделка в другом выпуске не меняет этот предел. Чтобы соблюсти исходную цель, требуется цена, позволяющая проверить остаток или подготовить сокращение позиции

## Одна база для трех режимов

Каждый режим рассматривает те же {lock['n']} условных переходов с окончанием по 28 июня 2019 года. В последних четырех столбцах считаются кандидаты, проходящие требование режима к наличию цен, до проверки остальных ограничений. Столбцы потерь могут пересекаться. Пропуск только новых покупок в режиме skip добавляет даты с заявками относительно complete. Число таких дат - {skip['orders'] - strict['complete']['orders']}

| Режим | Цен достаточно | Цен недостаточно | Отказ по условиям | Пустое действие | С заявками | Недоступная цель при x = 0 | Недоступная цель при x = X | Потеря от ограничений | Потеря от округления |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(mode_lines)}

## Как разложена потеря вложения

W - сумма всех целей, Wₖ - сумма целей по известным ценам. U - сумма покрытой части кандидата до округления. Берется минимум применимых границ, с нижним пределом ноль. Это сумма индивидуальных потолков, остаток общего потолка после X, удерживаемые доли плюс доступные покупки и, когда он действует, предел затрат из-за замороженной позиции. F - стоимость покрытой части после округления до целых акций

Нижняя и верхняя границы акций в долях входящего счета равны F и F + X. Для каждого возможного остатка x между 0 и X выполняется W − (F + x) = (W − Wₖ − x) + (Wₖ − U) + (U − F). Слагаемые измеряют влияние цен без покрытия, ограничений на покрытой части и целых лотов. Отмененные новые покупки входят в первое слагаемое. При x = X на отказанном кандидате оно может стать отрицательным, если старая неопределенная часть может стоить выше ее цели

Капитал после расходов равен A = 1 − aB − bS. Ставки дополнительных расходов a и b равны 0,002001 при покупке и 0,001999 при продаже. Продажи S включают обязательные выходы. По замороженным позициям сделок нет, поэтому A одинаков для всех x. После расходов соответствующие границы равны F/A и (F + X)/A

{exposure_text}

| Среднее по {lock['orders'] + lock['empty']} допущенным lock, включая пустые действия | Ненулевых вкладов | % капитала |
|---|---:|---:|
{chr(10).join(amount_lines)}

Средние вложений и их разложения даны только на общей допущенной группе lock. Ограничены суммы с малой поддержкой и результаты, по которым такие суммы можно восстановить. Для последующих 30 переходов есть только счетчики

## Пример на условном счете

На счете 100 000 USD прежняя позиция без цены имеет верхнюю оценку 8 000 USD при цели 6 000 USD. По новому выпуску с ценой 100 USD и целью 5 000 USD кандидат покупает 50 акций. Капитал после расходов составляет 99 989,995 USD. Прежняя позиция по верхней оценке укладывается в потолок в 10% этого капитала, но превышает запрос на 2 000 USD. Общий процентный потолок и касса также проходят. Заявки по этому кандидату не выдаются

Оболочка X описывает округление при неизвестной положительной цене в разовой пробе. Для оценки исполнения, рыночного риска и доходности нужны отдельные данные

[Счетчики](coverage.csv), [средние вложения и потерь](exposure.csv)
"""


def run(data, output):
    output.mkdir()
    scope = dict(signals=0, ready=0, strict_signals=0, strict_ready=0)
    counts = {(window, mode): Counter() for window in WINDOWS for mode in feed.MODES}
    day, amounts, admitted = "", [], []
    status, reason = "OK", None
    try:
        for s in feed.walk(data):
            verify(s["day"] > day, "Повтор или обратный порядок даты")
            day = s["day"]
            values = measure(s)
            per_mode = {mode: mode_counts(s, values, mode) for mode in feed.MODES}
            window = "strict" if s["end"] <= feed.STRICT_END else "late"
            for mode, counts_for_mode in per_mode.items():
                counts[window, mode].update(counts_for_mode)
            scope["signals"] += 1
            scope["ready"] += s["ready"]
            if window == "strict":
                scope["strict_signals"] += 1
                scope["strict_ready"] += s["ready"]
                if per_mode["lock"]["empty"] or per_mode["lock"]["orders"]:
                    verify(values["high"] <= values["requested"], "Допуск выше суммы целей")
                    admitted.append((s["group"], values))
        verify(scope["signals"] == 137 and scope["strict_signals"] == 107,
               "Неполная календарная поддержка")
        lock = counts["strict", "lock"]
        verify(len(admitted) == lock["empty"] + lock["orders"], "База средних расходится с допуском")
        verify(lock["orders"] - counts["strict", "skip"]["orders"] == lock["orders_with_unpriced_old"],
               "Не сходятся дополнительные допуски")
        if admitted:
            amounts = averages(admitted)
        else:
            status, reason = "UNKNOWN", "В основном окне нет допущенных кандидатов lock"
    except StudyStop as error:
        status, reason = "STOP", str(error)
    except (FileNotFoundError, KeyError):
        status, reason = "UNKNOWN", "Отсутствует обязательный файл или поле разрешенного потока"
    except (ValueError, ArithmeticError, RuntimeError, OSError):
        status, reason = "STOP", "Ошибка чтения, проверки входов или численного расчета"

    coverage = [dict(window=window, mode=mode, **counts[window, mode])
                for window in WINDOWS for mode in feed.MODES if counts[window, mode]]
    summary = dict(scope=scope, status=status, coverage=coverage, strict_admitted_lock=len(admitted))
    if coverage:
        write_csv(output / "coverage.csv", coverage)
    if status == "OK":
        write_csv(output / "exposure.csv", amounts)
        chapter = section(coverage, amounts)
    else:
        summary["reason"] = reason
        chapter = f"# Вложение при неполном наборе цен\n\n{status} - {reason}\n"
    (output / "section.md").write_text(chapter, encoding="utf-8")
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    return status


if __name__ == "__main__":
    repo, destination, data = map(Path, sys.argv[1:])
    if not (repo / "research/hq_reviews/r139/CONTRACT.md").is_file():
        raise SystemExit("Нужен корень копии R139")
    print(run(data, destination))
