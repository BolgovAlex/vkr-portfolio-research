"""Выходы R119 Sol 4 по опубликованным месячным численностям."""

import argparse
import csv
import json
import sys
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

# Прямой запуск с -I исключает каталог сценария из sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from analysis import DECISION, OUTCOME, analyze

CYCLE = Path("research/hq_reviews/r119")
BASE = "45590d3fb4777c0f23d5be214fbb85172a18133d"
UNKNOWN = "UNKNOWN"
PREVIOUS_CHECK = "https://github.com/BolgovAlex/vkr-portfolio-research/blob/d8077784ba7c6fcd84a0175c562d8498d0bb674c/research/hq_reviews/r118/README.md"
NAMES = {
    "train_pairs": "train, пары", "train_uses": "train, включения",
    "current": "current", "common": "common",
}


def _n(value):
    return format(value, ",").replace(",", " ")


def _pct(ratio):
    if ratio is None:
        return UNKNOWN
    percent = 100 * Decimal(ratio.numerator) / Decimal(ratio.denominator)
    return format(percent, ".4f").replace(".", ",") + "%"


def _machine(value):
    if value is None:
        return UNKNOWN
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {key: _machine(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_machine(item) for item in value]
    return value


def _scope(root):
    folder = root / CYCLE / "shared"
    with (folder / "scope.json").open(encoding="utf-8") as file:
        source = json.load(file)
    if (source["packages"], source["first"], source["last"]) != (600, "1972-01", "2021-12"):
        raise ValueError("STOP временные границы выпуска")
    current = {
        name: sha256((folder / name).read_bytes()).hexdigest() for name in ("gaps.csv", "months.csv")
    }
    if any(hexdigest != source["public"][name] for name, hexdigest in current.items()):
        raise ValueError("STOP хеш открытой таблицы расходится с описью")
    return current


def summarize(root, result, input_hashes):
    return {
        "base_sha": BASE,
        "input_manifest": (CYCLE / "sol_4.sha256").as_posix(),
        "input_manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "input_hashes": input_hashes,
        "first_month": "1972-01",
        "last_month": "2021-12",
        "windows": result["windows"],
        "publication_time": UNKNOWN,
        "strict_path_from_new_end_price_only": UNKNOWN,
        "execution_price": UNKNOWN,
        "slippage": UNKNOWN,
        "strict_history_rule": "PRESERVED",
        "market_run": "STOP",
        "wind_requests": 0,
    }


def _row(*values):
    return "| " + " | ".join(map(str, values)) + " |"


def section(data, result):
    windows = data["windows"]
    main = {row["measure"]: row for row in windows if row["years"] == 25}
    pairs, uses, current = (main[name] for name in ("train_pairs", "train_uses", "current"))
    long = {row["measure"]: row for row in windows if row["years"] == 50}
    reasons = {
        (row["measure"], row["cause"]): row["n"]
        for row in result["causes"] if row["years"] == 25
    }
    lines = [
        "# Что котировки восстанавливают в месячных цепочках RET",
        "",
        f"Для 25-летнего окна котировки дополняют цепочку RET у {_n(pairs['q_gain'])} из "
        f"{_n(pairs['gaps'])} неполных учебных пар. У {_n(pairs['q_inside'])} из них цена на конце уже "
        f"положительна, поэтому котировка нужна внутри месяца. Еще {_n(pairs['q_end'])} цепочек заканчиваются "
        f"котировкой. С учетом повторов это {_n(uses['q_gain'])} из {_n(uses['gaps'])} включений неполных пар. "
        f"В текущем p60 целая альтернативная цепочка есть у {_n(current['q_gain'])} из {_n(current['gaps'])} "
        "неполных исходов",
        "",
        "## Покрытие четырех горизонтов",
        "",
        "Доля среди кандидатов использует все пары состава, доля среди пропусков только неполные строгие "
        "исходы. Для train в парах каждый выпуск и месяц учитываются один раз. Для train во включениях "
        "вес равен числу решений t, для которых месяц s входит в диапазон от t-61 до t-2. Предыстория "
        "может начинаться раньше планового окна. Строки current и common показывают разные определения дат",
        "",
        "| Лет | Срез | Все кандидаты | Неполные | Внутри / конец | q от всех / от неполных | Остаток, дат исхода / решений |",
        "| ---: | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in windows:
        lines.append(_row(
            row["years"], NAMES[row["measure"]], _n(row["candidates"]), _n(row["gaps"]),
            f"{_n(row['q_inside'])} / {_n(row['q_end'])}",
            f"{_pct(row['q_gain_share_candidates'])} / {_pct(row['q_gain_share_gaps'])}",
            f"{row['residual_outcome_dates']} / {row['residual_decision_dates']}",
        ))
    lines.extend([
        "",
        f"При плановых 50 годах current имеет {long['current']['decision_dates']} дат начиная с "
        f"{long['current']['first_decision']}, common имеет {long['common']['decision_dates']} с "
        f"{long['common']['first_decision']}. Недоступная ранняя предыстория сохраняется UNKNOWN. "
        "Дата остатка в train относится либо к завершению метки s, либо к решению t с хотя бы одной "
        "остаточной меткой в 60-месячном окне",
        "",
        "Таблица минимумов и максимумов для 25 лет сравнивает полные календарные годы. В последней строке "
        "каждое включение отнесено к году решения, которому нужна эта учебная метка. Граничные неполные годы "
        "и доли по обоим знаменателям есть в отдельной таблице",
        "",
        "| Срез и год, к которому отнесен вклад | Год минимума | q в минимуме | Год максимума | q в максимуме |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for row in result["year_extrema"]:
        if row["years"] == 25 and row["metric"] == "q_gain" and row["year_scope"] == "FULL_CALENDAR_YEARS":
            label = "год решения" if row["calendar_axis"] == DECISION else "год исхода"
            lines.append(_row(
                f"{NAMES[row['measure']]}, {label}", row["minimum_years"], _n(row["minimum"]),
                row["maximum_years"], _n(row["maximum"]),
            ))
    lines.extend([
        "",
        "## Какие сведения различают разрывы",
        "",
        "По условию допуска цена на закрытии перед первым переходом месяца положительна. Если q = 1 "
        "и конец положителен, численный RET "
        "известен на каждом переходе, а для цен разрешены положительные отметки и котировки. При одних "
        "положительных отметках внутри месяца цепочка удовлетворяла бы строгому критерию, тогда пары "
        "не было бы в gaps. Следовательно, хотя бы одна котировка нужна внутри. При q = 1 и котировке "
        "на конце внутренние котировки могут присутствовать или отсутствовать",
        "",
        "| Наблюдаемые коды конца и q | Внутри месяца | После замены лишь последней цены |",
        "| --- | --- | --- |",
        "| Котировка, численный RET, q = 1 | Все внутренние цены положительны, RET численный | Строгая цепочка полна |",
        "| Котировка, численный RET, q = 1 | Есть внутренняя котировка, RET численный | Сохраняется внутренняя котировка |",
        "| Положительная цена, численный RET, q = 0 | Нет одной внутренней цены, RET численный | Нужна внутренняя цена |",
        "| Положительная цена, численный RET, q = 0 | Цены положительны, один внутренний RET нечисленный | Нужен внутренний RET |",
        "",
        f"Из {_n(pairs['residual'])} остаточных учебных пар 25-летнего окна у {_n(pairs['absent'])} "
        f"отсутствует конечная строка. У {_n(reasons['train_pairs', 'END_PRICE_BLANK'])} конечная цена пуста. "
        f"Нулевых цен на конце здесь {_n(reasons['train_pairs', 'END_PRICE_ZERO'])}. Еще у "
        f"{_n(reasons['train_pairs', 'INTERIOR_BREAK_UNRESOLVED'])} пар положительный конец и "
        f"численный конечный RET, а у {_n(reasons['train_pairs', 'END_QUOTE_OTHER_BREAK'])} пары с конечной "
        "котировкой остается иной пробел. Код численного RET включает нулевой RET. Пустое поле, буквенный "
        "и специальный код и отсутствие строки учитываются отдельно",
        "",
        "## Верхняя граница эффекта одной конечной цены",
        "",
        "При замене только последней цены все RET и внутренние отметки остаются заданными. Кандидат требует "
        "численного конечного RET при отсутствии положительной цены на конце. В верхнюю границу "
        "входят q-цепочки с конечной котировкой, а также ноль или пустая цена при численном конечном RET. "
        "Котировка с q = 0 исключается, поскольку ее допуск уже оставил другой разрыв. "
        "Искомое число может быть меньше верхней границы, внутренние коды по дням не переданы",
        "",
        f"Для 25-летнего current p60 верхняя граница по кодам равна {current['last_price_upper']} парам из "
        f"{_n(current['gaps'])} неполных ({_pct(current['last_price_upper_share_gaps'])}). Это "
        f"{_pct(current['last_price_upper_share_candidates'])} всех кандидатов. "
        f"Для учебных пар граница равна {pairs['last_price_upper']}, а для повторных включений "
        f"{_n(uses['last_price_upper'])}. Отдельная дневная проверка R118 выделяла 36 кандидатов current p60 "
        "с непрерывной строгой предысторией до последней сессии и численным RET на конце. "
        f"Она дает более узкую границу, наличие требуемой положительной цены остается UNKNOWN. [R118]({PREVIOUS_CHECK})",
        "",
        "В программе сохраняются строгие признаки на сигнале и отдельный флаг q для ретроспективной "
        "проверки альтернативной цепочки. Цепочка RET может использовать котировку, а цена исполнения "
        "и проскальзывание требуют сведений о заявке, сделке, времени, количестве и площадке. "
        "Они остаются UNKNOWN. Время публикации версии также UNKNOWN. Рыночный расчет STOP",
        "",
        "[Окна](windows.csv), [годовые вклады](annual.csv), [минимумы и максимумы](year_extrema.csv), "
        "[причины](causes.csv), [коды конца](end_codes.csv)",
    ])
    return "\n".join(lines) + "\n"


def run(root, out):
    input_hashes = _scope(root)
    result = analyze(root / CYCLE / "shared")
    summary = summarize(root, result, input_hashes)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in result.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: _machine(value) for key, value in row.items()} for row in rows)
    (out / "summary.json").write_text(
        json.dumps(_machine(summary), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary, result), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root, args.out)
