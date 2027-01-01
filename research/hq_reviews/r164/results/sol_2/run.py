"""Выпуск счетчиков и статусов R164"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import BLOCKS, evaluate, feed

BOOK_ORDER = ("H", "M", "B", "E")
LABELS = {
    "ADVANTAGE": "преимущество SPLIT",
    "CONTROL_ADVANTAGE": "преимущество контроля",
    "CLOSE": "практическая близость",
    "INCONCLUSIVE": "недостаточно подтверждения",
    "UNKNOWN": "UNKNOWN",
}


def _joint_sentence(h, m):
    if h == m == "ADVANTAGE":
        return "При основном пределе преимущество SPLIT перед CUT подтверждено у обеих книг H и M"
    if h == m == "CLOSE":
        return ("При основном пределе практическая близость SPLIT и CUT "
                "подтверждена у обеих книг H и M")
    return (
        "Совместный критерий преимущества перед CUT при основном пределе не выполнен. "
        f"У H - {LABELS[h]}, у M - {LABELS[m]}"
    )


def section(data):
    title = "# R164. Чистый рост после покупки в два этапа"
    if data["status"] == "STOP":
        return title + (
            "\n\nSTOP - проверка полного календаря или оценок не пройдена\n\n"
            "Парные результаты UNKNOWN\n"
        )

    result, checks = (data[key] for key in ("result", "checks"))
    primary = str(feed.PRIMARY)
    lines = [
        title,
        "",
        "На 270 месячных переходах разработки США SPLIT, CUT, WAIT и FULL "
        "оцениваются из одного входящего состояния каждой книги с комиссией 10 б.п. "
        "на покупку и продажу. CUT сокращает покупки до доступной кассы. WAIT при "
        "нехватке кассы откладывает все покупки. SPLIT сначала оплачивает доступную "
        "часть, затем покупает остаток после поступления выручки в пределах цены. "
        "FULL - полный пакет по прежней отметке",
        "",
        "Основная проверка использует предельную надбавку 10 б.п. к цене второй "
        "покупки. Для каждой даты берем ln(следующая оценка SPLIT / следующая "
        "оценка контроля). В среднем остаются все 270 пар, включая нулевые. "
        "Границы 95% получены 10 000 круговыми блочными повторами с общими датами "
        "для пары, начальное число генератора 1729. Длина блока 6 месяцев, "
        "чувствительность 3 и 12",
        "",
        "ADVANTAGE требует среднего не ниже δ = ln(1,005)/12 и нижней границы "
        "выше нуля. CONTROL_ADVANTAGE использует симметричный критерий. Для "
        "CLOSE весь интервал должен лежать строго внутри (−δ, δ). INCONCLUSIVE "
        "означает, что ни один из этих критериев не достигнут. UNKNOWN отмечает "
        "менее пяти разных опорных месяцев у оценки или границы. "
        "[Критерии S01](../../../../../stage_close/s01/README.md)",
        "",
        "## Основное сравнение при предельной цене",
        "",
        "| Книга | CUT, блок 3 | CUT, блок 6 | CUT, блок 12 | WAIT, блок 6 | FULL, блок 6 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for b in BOOK_ORDER:
        cell, other = result[b][primary], checks[b][primary]
        cut = [cell["cut"] if n == 6 else other["cut_blocks"][str(n)] for n in BLOCKS]
        lines.append("| " + " | ".join([b, *cut, cell["wait"], other["full_at_limit"]]) + " |")
    h, m = (result[b][primary]["cut"] for b in "HM")
    lines.extend(["", _joint_sentence(h, m)])
    if all(result[b][primary]["wait"] == checks[b][primary]["full_at_limit"] == "CLOSE"
           for b in BOOK_ORDER):
        lines.extend([
            "",
            "Практическая близость SPLIT к WAIT и FULL при предельной цене "
            "подтверждена у всех четырех книг",
        ])
    lines.extend(["", "## Знаки и зависимость от предела", ""])
    lines.extend([
        "| Книга | FULL с отложенной частью | SPLIT выше CUT при пределе | "
        "SPLIT ниже CUT при пределе | WAIT выше SPLIT без надбавки | "
        "Из них при строго большем масштабе SPLIT |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for b in BOOK_ORDER:
        cell, other = result[b][primary], checks[b][primary]
        fields = (
            b, cell["delayed"], cell["positive"], cell["negative"],
            cell["cheaper_wait_wins"], other["scale_reversal"],
        )
        lines.append("| " + " | ".join(map(str, fields)) + " |")
    lines.extend([
        "",
        "Знаки в таблице относятся к простой разности следующих оценок на всех "
        "270 датах с допуском 10⁻¹⁰. Счетчики отдельно для дат с отложенной частью "
        "FULL, статусы при фактической надбавке 0 и проверки по всей сетке находятся "
        "в summary.json",
        "",
        "| Предел цены, б.п. | H против CUT | M против CUT | B против CUT | E против CUT |",
        "| ---: | --- | --- | --- | --- |",
    ])
    for bp in feed.BPS:
        statuses = [result[b][str(bp)]["cut"] for b in BOOK_ORDER]
        lines.append(f"| {bp} | " + " | ".join(statuses) + " |")
    all_cut = {
        result[b][str(bp)]["cut"]
        for b in "HM"
        for bp in feed.BPS
    }
    if "ADVANTAGE" not in all_cut:
        lines.extend([
            "",
            "Ни у H, ни у M основной блок не подтвердил преимущество над CUT "
            "ни на одном пределе сетки",
        ])
    lines.extend([
        "",
        "## Почему масштаб и следующая оценка расходятся",
        "",
        "Для SPLIT и WAIT следующая оценка равна AG + (s − z)D, где s и z заданы "
        "в долях цены. При z = s порядок задают масштабы A, поскольку G один и тот "
        "же. При z = 0 прибавляется неиспользованный запас sD. У WAIT отложенная "
        "оплата может быть больше, поэтому прибавка может перевесить выигрыш "
        "SPLIT по A, особенно при падении оценки корзины",
        "",
        "На обеих ценах проверено тождество ln(SPLIT / X) = ln(SPLIT / FULL) + "
        "ln(FULL / X) для X = CUT и WAIT, а также возврат (s − z)D без пересмотра "
        "количеств. В сравнении уже учтена комиссия",
        "",
        "Это парные пробы разработки, каждая с прежнего состояния своего счета. "
        "Оценка относится к полностью подтвержденным продажам, полному зачислению "
        "выручки и цене второй покупки в пределах лимита. Фактическое исполнение, "
        "итоговый годовой рост и годовой VaR остаются UNKNOWN",
    ])
    return "\n".join(lines) + "\n"


def calculate(data):
    try:
        rows = feed.panel(Path(data), with_close=True)
        result, checks = evaluate(rows)
    except (ArithmeticError, KeyError, OSError, StopIteration, TypeError, ValueError):
        return {"result": None, "status": "STOP", "reason": "Проверка входа или оценки"}
    return {"result": result, "status": "OK", "months": len(rows), "checks": checks}


def main(root, out, data):
    if Path(root).resolve() != Path(__file__).resolve().parents[5]:
        raise SystemExit("STOP - корень копии не совпадает с путем программы")
    output = Path(out)
    output.mkdir(parents=True, exist_ok=False)
    payload = calculate(data)
    (output / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (output / "section.md").write_text(section(payload), encoding="utf-8")
    return 2 if payload["status"] == "STOP" else 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
