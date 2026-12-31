"""Три пары на общей панели и один отчет по четырем ориентирам"""

import csv
from decimal import Decimal
import json
from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from r142 import feed
from api import ANCHORS, CHECK, decompose
from publication import MIN_SUPPORT, disclose, support


PAIR_ORDER = ("B-H", "H-M", "B-M")
LABEL = dict(equal="Равные веса", candidate="Кандидат", control="Контроль", midpoint="Полусумма")
PARTS = dict(exposure="доля акций", selection="состав и веса", fees="комиссия", tie="равенство")
BASE_ES_PP = {"B-H": "0.835", "H-M": "-0.350", "B-M": "0.485"}
REV = "e0c90e357f48a72459fc7474a3a63dd1a856c3e3"


class StudyStop(ValueError):
    """Причина остановки для открытой сводки"""


def verify(ok, reason):
    if not ok:
        raise StudyStop(reason)


def sign(value):
    return "positive" if value > 0 else "negative" if value < 0 else "zero"


def leader(values):
    biggest = max(map(abs, values.values()))
    names = [name for name, value in values.items() if abs(value) == biggest]
    return names[0] if len(names) == 1 else "tie"


def table(panel):
    scope, cases = panel["scope"], panel["cases"]
    verify(scope["months"] == 270 and scope["windows"] == 259 and scope["ready"] == 205
           and scope["excluded"] == 30 and tuple(cases) == PAIR_ORDER,
           "Панель не совпадает с согласованным окном")
    columns, known, related = {}, [], []
    detailed = {}
    for pair, case in cases.items():
        verify(len(case["months"]) == scope["months"] and len(case["x"]) == scope["windows"],
               "Нарушена размерность пары")
        series, totals, stable = decompose(case)
        weighted_windows = tuple(
            w * (x - y) for w, x, y in zip(case["w"], case["x"], case["y"], strict=True)
        )
        linked = fsum(weighted_windows)
        total_es = feed.average(case["x"], case["wx"]) - feed.average(case["y"], case["wy"])
        verify(abs(total_es - linked) <= CHECK and f"{100 * total_es:.3f}" == BASE_ES_PP[pair],
               "Взвешенная разность не совпадает с ES R141")

        # Общий итог уже открыт в R141. Он тоже может раскрывать остаток
        fund = tuple(fsum((e, s)) for e, s in zip(series["equal", "exposure"],
                                                 series["equal", "selection"], strict=True))
        related.append(fund)
        known.append(tuple(fsum((a, fee)) for a, fee in zip(fund, series["fees"], strict=True)))
        for guide in ANCHORS:
            parts = (totals[guide, "exposure"], totals[guide, "selection"], totals["fees"])
            verify(abs(fsum(parts) - total_es) <= CHECK, "Не сходится годовое разложение ES")
        detailed[pair] = dict(totals=totals, es=total_es, gap_support=support(weighted_windows), stable=stable)

        for guide in ANCHORS:
            for key in ("exposure", "selection"):
                columns[pair, guide, key] = series[guide, key]
        columns[pair, "shared", "fees"] = series["fees"]

    visible = disclose(columns, known, related)
    rows = []
    for pair, stats in detailed.items():
        for guide in ANCHORS:
            row = dict(pair=pair, anchor=guide, months=scope["months"], windows=scope["windows"],
                       es_gap_pp=f"{100 * stats['es']:.6f}" if stats["gap_support"] >= MIN_SUPPORT else "WITHHELD",
                       gap_windows_support=stats["gap_support"], stable=stats["stable"])
            signs = {}
            for key in ("exposure", "selection", "fees"):
                path = (guide, key) if key != "fees" else "fees"
                code = (pair, guide if key != "fees" else "shared", key)
                value = stats["totals"][path]
                signs[key] = value
                row[f"{key}_pp"] = f"{100 * value:.6f}" if code in visible else "WITHHELD"
                row[f"{key}_months_support"] = support(columns[code])
                row[f"{key}_sign"] = sign(value)
            row["largest_abs"] = leader(signs)
            rows.append(row)
    return rows


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def section(scope, rows):
    def ru(value):
        return "ограничено" if value == "WITHHELD" else value.replace(".", ",")

    def signed(value):
        prefix = "+" if value != "WITHHELD" and Decimal(value) > 0 else ""
        return prefix + ru(value)

    groups = {pair: [r for r in rows if r["pair"] == pair] for pair in PAIR_ORDER}
    main = groups["B-H"][0]
    lines, notes = [], []
    for pair in PAIR_ORDER:
        pairs_rows = groups[pair]
        for row in pairs_rows:
            cells = (pair, LABEL[row["anchor"]], *(signed(row[f"{k}_pp"])
                     for k in ("exposure", "selection", "fees")), signed(row["es_gap_pp"]),
                     PARTS[row["largest_abs"]])
            lines.append("| " + " | ".join(cells) + " |")
        leaders = ", ".join(dict.fromkeys(PARTS[r["largest_abs"]] for r in pairs_rows))
        signs = {
            "positive": "положительный", "negative": "отрицательный", "zero": "нулевой",
        }
        selection_signs = ", ".join(dict.fromkeys(signs[r["selection_sign"]] for r in pairs_rows))
        notes.append(f"- {pair}. Знак вклада состава - {selection_signs}. Наибольший модуль - {leaders}")

    key_result = "Для B-H основной расчет использует ориентир равных весов"
    if main["es_gap_pp"] != "WITHHELD":
        key_result = f"Разность ES95 для B-H составляет {signed(main['es_gap_pp'])} п.п"
    if all(main[f"{key}_pp"] != "WITHHELD" for key in ("exposure", "selection", "fees")):
        key_result += (
            f". При равновесном ориентире вклад общей доли акций равен {signed(main['exposure_pp'])} п.п., "
            f"состава и весов {signed(main['selection_pp'])} п.п., прямой комиссии {signed(main['fees_pp'])} п.п"
        )
    stability = (
        "У B-H вклад состава положителен и лидирует по модулю во всех четырех вариантах"
        if main["stable"] else
        "У B-H критерий устойчивого положительного лидерства состава по модулю не выполнен"
    )
    interpretation = ""
    if main["stable"] and all(r["selection_pp"] != "WITHHELD" for r in groups["B-H"]):
        bounds = [Decimal(r["selection_pp"]) for r in groups["B-H"]]
        interpretation = (
            f"У B-H вклад состава меняется от {ru(f'{min(bounds):.3f}')} до "
            f"{ru(f'{max(bounds):.3f}')} п.п. при неизменном лидере"
        )
        if all(main[key] != "WITHHELD" for key in ("es_gap_pp", "fees_pp")):
            fund = Decimal(main["es_gap_pp"]) - Decimal(main["fees_pp"])
            interpretation += (
                f". После компенсации вкладом общей доли акций акционная часть увеличивает "
                f"разность ES95 на {ru(f'{fund:.3f}')} п.п. при каждом ориентире"
            )
    return f"""# Из чего складывается годовая разность ES95

{key_result}

{stability}

Сравнение охватывает {scope['windows']} перекрывающихся годовых окон из {scope['months']} месячных переходов по 28 июня 2019 года. Включены {scope['months'] - scope['ready']} месяцев с общим отказом от выбора акций. Акционные вклады в этих месяцах равны нулю, комиссия выхода учтена. B - Келли с бустингом, H - исторический Келли, M - календарный Марковиц. Положительное число означает большую потерю кандидата. Доли и сделки взяты из прежних состояний счетов при комиссии 3 б.п. на сторону

## Проверка четырех ориентиров

| Пара | Ориентир | Доля акций, п.п. | Состав и веса, п.п. | Комиссия, п.п. | Разность ES95, п.п. | Наибольший модуль |
|---|---|---:|---:|---:|---:|---|
{chr(10).join(lines)}

{chr(10).join(notes)}

{interpretation}

Веса w связывают разные худшие окна двух счетов. Коэффициент k переносит ежемесячный вклад в годовую разность. Сумма трех вкладов для каждого ориентира сверена с ES кандидата минус ES контроля с допуском 10⁻¹⁰ в долях капитала. 30 поздних переходов исключены

Пусть qₓ и qᵧ - суммарные доли акций кандидата и контроля, rₓ и rᵧ - доходности их акционных частей, Δq = qᵧ − qₓ, Δr = rᵧ − rₓ. При ориентире u вклад доли равен Δq × u, вклад состава покрывает остаток акционной разности. Прямые комиссии при смене ориентира постоянны. Разложение акционной разности от кандидата содержит взаимодействие Δq × Δr

| Ориентир u | Часть взаимодействия, отнесенная к доле акций |
|---|---|
| rₓ, кандидат | Ноль. Все взаимодействие входит в состав |
| rᵧ, контроль | Все Δq × Δr |
| (rₓ + rᵧ) / 2 | Половина Δq × Δr |
| m, равные веса | Добавка Δq × (m − rₓ) к ориентиру кандидата. Заранее фиксированной доли взаимодействия здесь нет |

Если у одной стороны нет акций, доходность равновесной корзины используется только как ориентир. При замене u на u′ добавка к доле Δq × (u′ − u) вычитается из состава. Цены, доли и состояния при этом остаются прежними

## Проверяемый вывод для конструкции

Проверяемый вывод для B относительно H касается распределения весов внутри акционной части. Сравнение нормированных долей на прежних счетах показывает, сохраняет ли состав положительный знак и наибольший модуль при смене ориентира. {stability}

Разность ES характеризует целые политики на последовательности собственных состояний. У B и H различаются прежние позиции, свободные деньги и объем сделок. Вклад состава включает эти накопленные эффекты. Отдельный эффект прогноза при одинаковом входящем состоянии требует своего сравнения

## Пример на вымышленных данных

В годовом окне меняется только один месяц. Доходности трех бумаг равны −50%, −12,5% и +50%. Кандидат держит 50% капитала в первой бумаге, контроль - 25% во второй. Комиссии равны нулю. В одинаково устроенных окнах разность ES95 равна 21,875 п.п. При равновесном ориентире в долю попадает 1,0417 п.п., в состав 20,8333 п.п. При ориентире кандидата в долю попадает 12,5 п.п., в состав 9,375 п.п. Общий результат тот же, крупнейший вклад меняется

[Агрегаты и поддержка](components.csv), [исходное сравнение ES95](https://github.com/BolgovAlex/vkr-portfolio-research/blob/{REV}/research/hq_reviews/r141/acceptance/CHAPTER.md?plain=1#L27-L32)
"""


def run(data, output):
    output.mkdir()
    scope, reason = {}, None
    status = "OK"
    try:
        panel = feed.panel(data)
        scope = panel["scope"]
        rows = table(panel)
    except StudyStop as error:
        status, reason = "STOP", str(error)
    except (FileNotFoundError, KeyError):
        status, reason = "UNKNOWN", "Отсутствует обязательный файл или поле разрешенной панели"
    except (ValueError, StopIteration, ArithmeticError, RuntimeError, OSError):
        status, reason = "STOP", "Ошибка календаря, входа или численного разложения разрешенной панели"

    summary = dict(scope=scope, status=status)
    if status == "OK":
        write_csv(output / "components.csv", rows)
        summary["pairs"] = {r["pair"]: dict(stable=r["stable"], es_gap_pp=r["es_gap_pp"])
                            for r in rows if r["anchor"] == "equal"}
        chapter = section(scope, rows)
    else:
        summary["reason"] = reason
        chapter = f"# Из чего складывается годовая разность ES95\n\n{status} - {reason}\n"
    (output / "section.md").write_text(chapter, encoding="utf-8")
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    return status


if __name__ == "__main__":
    repo, destination, data = map(Path, sys.argv[1:])
    if not (repo / "research/hq_reviews/r142/CONTRACT.md").is_file():
        raise SystemExit("Нужен корень копии R142")
    print(run(data, destination))
