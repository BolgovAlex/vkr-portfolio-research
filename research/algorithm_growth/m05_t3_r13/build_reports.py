"""Один расчет для таблиц, текста главы 6 и данных рисунка."""
import argparse
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
import io
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import history
import money
import paired


MODEL = {
    "confidence": "99/100",
    "error_mode": "shared",
    "lower_price_error": "-1/100",
    "upper_price_error": "1/100",
    "law": "U3",
    "law_mode": "common",
    "execution": "fixed",
    "writeoff": "after_last_decision",
}
METHODS = {"kelly": "Келли", "markowitz": "Марковиц"}
FAMILIES = {"series": "серии", "separated": "разнесение"}


def json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode()


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def load_json(path):
    return json.loads(path.read_bytes())


def fmt(value, digits=6, signed=False):
    ratio = Fraction(value)
    with localcontext() as context:
        context.prec = 48
        number = Decimal(ratio.numerator) / Decimal(ratio.denominator)
        sign = "+" if signed else ""
        return f"{number:{sign},.{digits}f}".replace(",", " ").replace(".", ",")


def math_number(value, digits):
    return fmt(value, digits).replace(",", "{,}").replace(" ", r"\,")


def calculate(root):
    mode = load_json(root / "model.json")
    if mode != MODEL:
        raise ValueError("Требуются общие ошибка цены и закон U3 при фиксированных исполнениях")
    source = root / "sources"
    base, hq, sol, u4 = (source / name for name in ("base", "hq13", "sol", "u4"))
    cash = money.compute(base, hq, sol)
    comparison = paired.compute(base, hq, sol, u4)
    if comparison["price_error"] != {
        "mode": mode["error_mode"], "lower": mode["lower_price_error"],
        "upper": mode["upper_price_error"],
    } or comparison["confidence"] != mode["confidence"]:
        raise ValueError("Полоса общей ошибки расходится с моделью")
    return {
        "model": mode, "money": cash, "paired": comparison,
        "history": history.compute(root / "history", hq, sol), "new_engine_calls": 0,
    }


def book_rows(cash):
    for book in cash["rows"]:
        row = {name: value for name, value in book.items() if name != "law_mass"}
        for family in FAMILIES:
            weight = book["law_mass"].get(family, {"intercept": "0", "q_coefficient": "0"})
            row[f"{family}_mass_intercept"] = weight["intercept"]
            row[f"{family}_mass_q_coefficient"] = weight["q_coefficient"]
        yield row


def risk_rows(comparison):
    for book in comparison["full"]["pieces"]:
        yield {
            **{name: book[name] for name in ("calendar", "family", "q_interval", "q_lower", "q_upper",
                                              "q_lower_closed", "q_upper_closed", "kelly_R", "markowitz_R")},
            **{f"{mode}_{side}_usd": book[mode][side]["difference"]
               for mode in ("zero", "full", "partial") for side in ("minimum", "maximum")},
            "partial_shift_low_usd": book["partial_shift"][0],
            "partial_shift_high_usd": book["partial_shift"][1],
        }


def observed_rows(cash, comparison):
    keys = {}
    for book in cash["rows"]:
        keys.setdefault(book["trace_sha256"], []).append(book["key"])
    for digest, amount in sorted(comparison["nine"]["observed"].items()):
        yield {"trace_sha256": digest, "keys": " | ".join(keys[digest]), "observed_R_usd": amount}


def figure_data(state):
    money_summary = state["money"]["summary"]
    paired_result = state["paired"]["full"]
    losses = []
    differences = []
    labels = {"limit-value": "Лимит " + fmt(money_summary["loss_limit_usd"], 0) + " USD"}
    for method, row in money_summary["worst_by_method"].items():
        losses.append({"method": method, "label": METHODS[method], "usd": row["loss_usd"]})
        labels["loss-" + method] = fmt(row["loss_usd"], 2)
    for row in paired_result["groups"]:
        slug = row["calendar"] + "-" + row["family"]
        differences.append({**row, "id": slug, "label": f"{row['calendar']} / {FAMILIES[row['family']]}"})
        labels["low-" + slug] = fmt(row["minimum"], 2)
        labels["high-" + slug] = fmt(row["maximum"], 2)
    return {
        "limit_usd": money_summary["loss_limit_usd"], "losses": losses,
        "confidence_percent": fmt(100 * Fraction(state["model"]["confidence"]), 0),
        "differences": differences, "numeric_labels": labels,
    }


def chapter(state):
    cash = state["money"]
    s, t = cash["summary"], cash["terra"]
    compare = state["paired"]
    low, high = (compare["full"][name] for name in ("minimum", "maximum"))
    n = compare["nine"]
    effect = compare["partial"]["affected"][0]
    max_rights = s["max_R_keys"]
    loss_rows = "\n".join(
        f"| {METHODS[method]} | {fmt(row['loss_usd'])} | {fmt(row['slack_usd'])} |"
        for method, row in s["worst_by_method"].items()
    )
    counts = s["counts"]
    capital = fmt(s["initial_usd"], 0)
    limit = fmt(s["loss_limit_usd"], 0)
    cap, haircut, err = (fmt(100 * Fraction(s[k]), 0) for k in
                          ("target_equity_cap", "terminal_equity_haircut", "worst_price_error"))
    precision = fmt(100 * Fraction(state["model"]["confidence"]), 0)
    observed = tuple(Fraction(value) for value in n["observed"].values())
    nonzero = " и ".join(fmt(value, 2) for value in sorted(x for x in observed if x))
    portfolio = r"$V=C+U+E+R$"
    initial_math = math_number(s["initial_usd"], 0)
    retention = Fraction(s["terminal_equity_retained"])
    write_down = Fraction(s["terminal_equity_haircut"])
    loss = f"$L^*={initial_math}-V+{math_number(1 - retention, 3)}E+R$"
    relative = (rf"$X_i(\delta,r)={initial_math}-V_i+({math_number(write_down, 2)}"
                rf"+{math_number(1 - write_down, 2)}\delta)E_i+r_{{h(i)}}$")
    weights = {int(row["regime"]): row["regime_weight"] for row in cash["rows"]}
    modes = ", ".join(weights[mode] for mode in sorted(weights))
    max_rights_regime = max_rights[0].split("/")[1]
    return f"""# Глава 6. Допуск и сравнение годового риска

## Проверка целевого потолка акций

Начальный капитал равен {capital} USD. Потолок целевой доли акций {cap}% применяется к структуре на сигнале. После последнего решения оценку акций снижаем на {haircut}% и применяем неблагоприятную относительную ошибку {err}% к оставшейся оценке. На позиции сохраняется коэффициент оценки {fmt(s['terminal_equity_retained'], 3)}. Непогашенные денежные права списываются в конце горизонта

До стресса стоимость книги равна {portfolio}, где C - доступная касса, U - выручка от продаж в расчетах, E - оценка позиций, R - начисленные и еще не погашенные денежные права. Остаток R восстанавливается из начислений и выплат. Продажи в расчетах входят в NAV по модели. Потеря после полного списания равна {loss}. При частичном списании прибавка к потере лежит в отрезке от 0 до R в каждой книге при фиксированных исполнениях

В тесте {s['keys']} ключей и {s['distinct_trace_sha256']} разных хешей трасс. {s['checked_calls_t2']} книг повторены в T2, остальные приняты в T1. Все {counts['PASS']} потерь укладываются в порог {limit} USD. В {s['unsettled_sales_positive']} книгах на последнюю дату есть выручка в расчетах. В {s['rights_positive_total']} книгах R положителен. Максимум {fmt(s['max_R_usd'], 2)} USD достигается у Келли в {len(max_rights)} книгах календаря C в режиме {max_rights_regime}

| Метод | Максимальная потеря, USD | Запас до лимита, USD |
| --- | ---: | ---: |
{loss_rows}

Строгое превышение имеет нулевую вероятность во всех {len(cash['laws'])} законах для любого q от 0 до 1. Повторяющиеся хеши сохраняют отдельные массы. Сценарные ключи представляют альтернативные книги на закрепленных календарях разработки

## Разность VaR99 при общей ошибке

На каждом календаре и в каждом семействе к обоим методам применяем один закон и одну ошибку δ в пределах ±{err}%. Массы ценовых режимов равны {modes}. У штатной маски масса 1−q, у двух парных масок по q/2. Режим и маска независимы в принятом законе. Для каждой книги расчет использует {relative}, где r одинаково во всех появлениях одного хеша

Вычитаем из нижнего квантиля потерь Келли уровня {precision}% такой же квантиль Марковица. На общем законе и при общей ошибке разность с полными остатками T2 положительна во всех {len(compare['full']['pieces'])} участках q. Минимум **{fmt(low['difference'], signed=True)} USD** достигается в {low['calendar']} при сериях, например при q = {low['q']} и δ = {fmt(100 * Fraction(low['error']), 0, True)}%. Квантили в этой точке равны {fmt(low['kelly_var'])} и {fmt(low['markowitz_var'])} USD. Максимум **{fmt(high['difference'], signed=True)} USD** также достигается в {high['calendar']} при сериях, например при q = {high['q']} и δ = {fmt(100 * Fraction(high['error']), 0, True)}%

Для девяти закрепленных хешей фактические данные T2 дают {len(observed) - sum(bool(value) for value in observed)} нулей и два ненулевых значения {nonzero} USD. При условной границе D = {fmt(n['D'])} USD для остальных неизвестных прав Марковица минимальный запас строгого знака равен **{fmt(n['minimum']['difference'], signed=True)} USD**. При полном наборе остатков расчет использует {s['distinct_trace_sha256']} известных сумм и все {s['keys']} весовых привязок

На всем диапазоне частичного списания от 0 до R порядок потерь в каждом семействе устойчив. Минимальный строгий зазор между проверенными парами равен {fmt(compare['partial']['pair_order']['minimum_gap'])} USD. Списание меняет разность VaR{precision} только на участке {effect['calendar']} / {FAMILIES[effect['family']]} при q в {effect['q_interval']}. Полное списание уменьшает разность на {fmt(compare['partial']['maximum_reduction'], 2)} USD. При частичном списании уменьшение лежит между 0 и этой суммой

![Допуск и разность годового риска](figure.svg)

Слева показаны худшие потери двух методов относительно порога. Справа нанесены минимумы и максимумы разности VaR{precision} в каждом календаре и семействе. Ноль соответствует равенству квантилей. Точные интервалы, включение точек q и свидетели различий приведены в [таблице участков](tables/var_by_q.csv) и [расчете](results.json)

Вывод относится к фиксированным сделкам и закрытым сценариям разработки. Изменение доступной кассы до подачи заявок потребует нового последовательного расчета. В приложении Terra B подтверждено отсутствие права в {t['registry_cases']} проверках реестра и {t['ordinary_nvt_cases']} проверках обычной NVT
"""


def reports(state):
    cash, comparison = state["money"], state["paired"]
    return {
        "results.json": json_bytes(state),
        "chapter6.md": chapter(state).encode(),
        "figure_data.json": json_bytes(figure_data(state)),
        "tables/books.csv": csv_bytes(list(book_rows(cash))),
        "tables/laws.csv": csv_bytes(cash["laws"]),
        "tables/var_by_q.csv": csv_bytes(list(risk_rows(comparison))),
        "tables/observed_nine.csv": csv_bytes(list(observed_rows(cash, comparison))),
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", nargs="?", type=Path, default=Path(__file__).resolve().parent)
    args = cli.parse_args()
    args.archive.mkdir(exist_ok=True)
    model = args.archive / "model.json"
    if not model.exists():
        model.write_bytes(json_bytes(MODEL))
    for relative, content in reports(calculate(args.archive)).items():
        path = args.archive / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as file:
            file.write(content)
