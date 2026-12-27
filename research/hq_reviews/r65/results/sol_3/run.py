"""Проверка закрепленных входов и выпуск таблиц и раздела ВКР"""

import csv
import hashlib
import json
import sys
from decimal import Decimal, ROUND_HALF_UP, localcontext
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
REVISION = "85557f0cc3d5abcc589ed5a80bad921c8706eb90"
MONTHS = {"01": "Январь", "02": "Февраль", "03": "Март", "04": "Апрель"}


def load_adapter():
    spec = spec_from_file_location("r65_sol_3_adapter", HERE / "adapter.py")
    implementation = module_from_spec(spec)
    spec.loader.exec_module(implementation)
    return implementation


cash = load_adapter()


def pins(root):
    manifest = HERE / "inputs.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        path = root / relative
        cash.need(path.is_file() and not path.is_symlink(), relative, "MISSING_PINNED_FILE", cash.UNKNOWN)
        cash.need(hashlib.sha256(path.read_bytes()).hexdigest() == digest, relative, "PINNED_HASH_MISMATCH")
    return hashlib.sha256(manifest.read_bytes()).hexdigest()


def write_table(out, name, data):
    if not data:
        return
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as dest:
        writer = csv.DictWriter(dest, fieldnames=list(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def usd(micro, places=2):
    if micro == cash.UNKNOWN:
        return micro
    amount = (Decimal(micro) / cash.MICRO).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return f"{amount:,.{places}f}".replace(",", " ").replace(".", ",")


def bp(value):
    return f"{Decimal(value):.2f}".replace(".", ",")


def horizon(rows):
    results = []
    for pair, data in cash.groups(rows, lambda r: r["pair"]).items():
        fields = ("accrued_micro", "after_fill_rule_micro", "after_fill_error_micro", "pay_rule_micro", "pay_error_micro")
        logs = ("total_log_gap_bp", "accrued_log_bp", "after_fill_error_log_bp", "pay_error_log_bp")
        with localcontext() as ctx:
            ctx.prec = 56
            signed_logs = {name: str(sum(Decimal(r[name]) for r in data)) if all(r[name] != cash.UNKNOWN for r in data)
                           else cash.UNKNOWN for name in logs}
        results.append(dict(pair=pair, **{name: cash.sum_money(r[name] for r in data) for name in fields}, **signed_logs))
    return results


def display_pair(pair):
    return pair.replace("-", "−")


def text_for_thesis(result, horizons):
    tables = result["tables"]
    p = next(r for r in horizons if r["pair"] == "B-M")
    example = next(r for r in tables["event_attribution"] if r["model"] == "B" and r["origin"] == "2020-03-10" and r["symbol"] == "AEE")
    dte = {r["model"]: r["signal_shares"] for r in tables["event_attribution"] if r["symbol"] == "DTE"}
    books = tables["book_months"]
    march_b = next(r for r in books if r["model"] == "B" and r["signal"] == "2020-02-28")
    end_rights = {r["model"]: r["rights_at_close_micro"] for r in books if r["end"] == cash.END}
    after = {r["model"]: r for r in tables["event_attribution"] if r["symbol"] == "SYY" and r["on_execution"]}
    first_m = next(r for r in tables["pair_months"] if r["signal"] == cash.START and r["pair"] == "H-M")
    march = next(r for r in tables["pair_months"] if r["end"] == "2020-03-31" and r["pair"] == "B-M")
    april = next(r for r in tables["pair_months"] if r["end"] == "2020-04-30" and r["pair"] == "B-M")
    comparison = []
    for row in tables["pair_months"]:
        if row["pair"] == "B-M":
            comparison.append(f"| {MONTHS[row['end'][5:7]]} | {usd(row['accrued_micro'], 4)} | "
                              f"{usd(row['after_fill_rule_micro'], 4)} | {usd(row['pay_rule_micro'], 4)} |\n")
    comparison.append(f"| За весь участок | {usd(p['accrued_micro'], 4)} | {usd(p['after_fill_rule_micro'], 4)} | {usd(p['pay_rule_micro'], 4)} |\n")
    outcomes = []
    for row in tables["concentration"]:
        if row["criterion"] != "STRICT_REVERSAL":
            continue
        selected = [r for r in tables["concentration_witness"] if r["pair"] == row["pair"] and r["criterion"] == "STRICT_REVERSAL"]
        keys = ", ".join(f"{r['symbol']} {r['origin'][8:]}.{r['origin'][5:7]} ({usd(r['gap_micro'], 3)})" for r in selected)
        outcomes.append(f"| {display_pair(row['pair'])} | {usd(row['initial_gap_micro'], 4)} | {row['minimum_events']} | "
                        f"{usd(row['max_shift_with_one_fewer_micro'], 4)} | {keys} | {usd(row['gap_after_witness_micro'], 4)} |\n")
    return f"""# Дивиденды в разнице результатов трех портфелей

С 31 декабря 2019 года по 30 апреля 2020 года начисленные дивидендные права уменьшили разницу Келли с бустингом (B) и календарного Марковица (M) на {usd(-p['accrued_micro'], 4)} USD. На шкале логарифмического роста это {bp(p['accrued_log_bp'])} б.п. при общей разнице {bp(p['total_log_gap_bp'])} б.п. Долларовые вклады переводятся в эту шкалу через собственный капитал книги в начале месяца и секущую логарифма сохраненных множителей роста. H обозначает Келли с историческим прогнозом

## Откуда берется начисление

Право в дату ex определяется по позиции до сделок. На датах после исполнения величина зависит от начального количества, изменения до цели, сокращения покупок по кассе и разницы между подачей и исполнением. Например, у бустинга по AEE с датой ex 10 марта цель {example['goal_shares']} акций дала бы {usd(example['target_micro'], 3)} USD прав. Касса уменьшила подачу до {example['submitted_change']} акций и сократила этот вклад на {usd(-example['cash_cut_micro'], 3)} USD. Лимитный отказ убрал еще {usd(-example['rejection_micro'], 3)} USD. Начисление равно нулю

У DTE 13 марта ставка неизвестна. До мартовской сделки у B было {dte['B']} акций, у H {dte['H']}, у M {dte['M']}. Все позиции закрылись до ex, поэтому суммы начального количества и изменения до цели по отдельности неизвестны, а их сумма по DTE равна нулю. Для бустинга объединенный вклад начальных позиций и целей по всем мартовским событиям составляет {usd(march_b['initial_plus_target_micro'])} USD. У T 8 апреля ставка тоже неизвестна. Нулевые остатки и отсутствие заявок дают нулевой вклад на всех шагах

## Что меняют два правила учета

В сохраненных сделках SYY 2 января позиции до исполнения были нулевыми. При ставке 0,45 USD учет по остаткам после исполнения ошибочно начислил бы {usd(after['H']['after_fill_error_micro'])} USD книге H и {usd(after['M']['after_fill_error_micro'])} USD Марковицу. Январский дивидендный вклад H−M сменил бы знак, с {usd(first_m['accrued_micro'])} до {usd(first_m['after_fill_rule_micro'])} USD

| Месяц | B−M по возникновению права, USD | B−M по остатку после торговли, USD | B−M по выплатам, USD |
| --- | ---: | ---: | ---: |
{''.join(comparison)}
Если признать доход по дате выплаты, мартовский B−M меняется с {usd(march['accrued_micro'])} на {usd(march['pay_rule_micro'])} USD, апрельский с {usd(april['accrued_micro'], 4)} на {usd(april['pay_rule_micro'])} USD. Выплаты по требованиям прошлых месяцев попадают в новый результат, а открытые требования на границе апреля выпадают. На 30 апреля у B остаются {usd(end_rights['B'], 3)} USD прав, у H {usd(end_rights['H'], 3)} USD, у M {usd(end_rights['M'], 4)} USD. По сохраненным счетам разница «выплаты минус начисления» равна открытому остатку прав в начале месяца минус остаток на закрытии месяца. Даты выплат нужны для анализа доступности кассы. Помесячная сумма выплат больше не используется как мера дивидендного вклада в рост

![Начисление и выплаты по месяцам](figure.svg)

## На скольких правах держится знак

Сумма по каждому выбранному выпуску и дате ex заменяется нулем одновременно во всех книгах. Для смены знака наиболее сильный эффект дают права, чей вклад направлен в ту же сторону, что исходная разность. Максимальный сдвиг от k исключений равен сумме k крупнейших таких вкладов по модулю. Столбец для k−1 показывает, что меньшего набора недостаточно. В каждом случае приведенный набор пересекает ноль

| Пара | Исходный вклад, USD | Минимум событий | Верхняя граница сдвига при k−1, USD | Исключаемые события и вклад каждого, USD | Остаток, USD |
| --- | ---: | ---: | ---: | --- | ---: |
{''.join(outcomes)}
Результат относится к знаку дивидендной части на сохраненных позициях. Позиции, расчетные даты и покупки при исключении событий остаются исходными. Фактическое брокерское зачисление и финансовый результат при другой торговой траектории остаются неизвестными
"""


def draw(result, out):
    series = [r for r in result["tables"]["pair_months"] if r["pair"] == "B-M"]
    svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox="0 0 880 420",
                     attrib={"role": "img", "aria-labelledby": "title desc", "font-family": "system-ui, sans-serif"})
    ET.SubElement(svg, "title", id="title").text = "Месячный дивидендный вклад B минус M"
    ET.SubElement(svg, "desc", id="desc").text = "В марте и апреле начисления и выплаты дают разные знаки дивидендного вклада"

    def add(tag, **attributes):
        return ET.SubElement(svg, tag, {key.replace("_", "-"): str(val) for key, val in attributes.items()})

    def label(x, y, value, size=17, weight=400):
        add("text", x=x, y=y, font_size=size, font_weight=weight, fill="#192c40").text = value

    def x_pos(micro):
        return 192 + (micro + 100 * cash.MICRO) * 552 // (140 * cash.MICRO)

    def bar(y, amount, shade):
        x, zero = x_pos(amount), x_pos(0)
        if amount:
            add("rect", x=min(x, zero), y=y - 9, width=max(2, abs(x - zero)), height=13, rx=2, fill=shade)
        place = x + 7 if amount >= 0 else x - 57
        label(place, y + 3, usd(amount, 2), 14)

    add("rect", width=880, height=420, fill="#ffffff")
    label(30, 38, "Как дата признания меняет дивидендный вклад B−M", 25, 700)
    label(30, 67, "USD на сохраненных позициях, январь - апрель 2020", 16)
    for tick in range(-100, 41, 20):
        x = x_pos(tick * cash.MICRO)
        add("line", x1=x, x2=x, y1=109, y2=357, stroke="#667b8d" if tick == 0 else "#dce4ed", stroke_width=1)
        label(x - 13, 377, str(tick), 14)
    for i, row in enumerate(series):
        y = 131 + i * 57
        label(31, y + 8, MONTHS[row["end"][5:7]], 17, 650)
        bar(y, row["accrued_micro"], "#11765f")
        bar(y + 21, row["pay_rule_micro"], "#a04a29")
    add("rect", x=33, y=395, width=17, height=10, rx=2, fill="#11765f")
    label(58, 406, "По дате права", 15)
    add("rect", x=202, y=395, width=17, height=10, rx=2, fill="#a04a29")
    label(228, 406, "По дате выплаты", 15)
    (out / "figure.svg").write_bytes(ET.tostring(svg, encoding="utf-8") + b"\n")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = dict(revision=REVISION, static_status="UNKNOWN", strict_gate="STOP", annual_attempts="CLOSED",
                  new_run="NOT_GRANTED", actual_payment="UNKNOWN", actual_spendability="UNKNOWN")
    try:
        cash.need(root.resolve() == cash.ROOT, "root", "REPOSITORY_ROOT_MISMATCH")
        status["input_manifest_sha256"] = pins(root)
        result = cash.analyze(root / cash.HQ / "r65/analysis", root / cash.HQ / "r63/fixed")
        status.update(static_status=result["status"], summary=result["summary"], issues=result["issues"])
        write_table(out, "book_attribution", result["rows"])
        for name, table in result["tables"].items():
            write_table(out, name, table)
        if "pair_months" in result["tables"]:
            pair_horizon = horizon(result["tables"]["pair_months"])
            write_table(out, "pair_horizon", pair_horizon)
        if result["status"] == "OK":
            q = result["summary"]
            cash.need((q["decision_keys"], q["scoped_events"], q["calendar_events"], q["account_event_rows"], q["book_months"])
                      == (224, 27, 33, 171, 12), "pinned_inputs", "UNEXPECTED_PINNED_COUNTS")
            (out / "diploma.md").write_text(text_for_thesis(result, pair_horizon), encoding="utf-8")
            draw(result, out)
    except cash.Issue as err:
        status["static_status"] = err.status
        status.setdefault("issues", []).append(err.row)
    finally:
        (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return status


if __name__ == "__main__":
    status = run(Path(sys.argv[1]), Path(sys.argv[2]))
    if status["static_status"] != "OK":
        raise SystemExit(1)
