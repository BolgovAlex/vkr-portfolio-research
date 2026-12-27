"""Повтор условных сроков и испытаний модуля прав"""

import csv
import hashlib
import json
import sys
from decimal import Decimal
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
REVISION = "2e694e492278696b17703e91caca26b151fa272e"


def module(name, path):
    spec = spec_from_file_location(name, path)
    source = module_from_spec(spec)
    spec.loader.exec_module(source)
    return source


rights = module("r64_sol_3_adapter", HERE / "adapter.py")
waits = module("r64_sol_3_waits", HERE / "waits.py")
demo = module("r64_sol_3_practice_rights", HERE / "practice_rights.py")
rules = module("r58_static_rights_rules", rights.HQ / "r58/results/sol_3/adapter.py")


def pins(root):
    manifest = HERE / "inputs.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        path = root / relative
        rules.require(path.is_file() and not path.is_symlink(), relative, "MISSING_PINNED_FILE", "UNKNOWN")
        rules.require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, relative, "PINNED_HASH_MISMATCH")
    return hashlib.sha256(manifest.read_bytes()).hexdigest()


def write_table(out, name, rows):
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as dest:
        writer = csv.DictWriter(dest, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def decimal(ratio):
    value = Fraction(ratio)
    return Decimal(value.numerator) / Decimal(value.denominator)


def pretty(ratio):
    return f"{decimal(ratio):.2f}".replace(".", ",")


def research_text(summary, evidence, hist, edited, terminal):
    stats = {(s["window_signal"], s["activity"], s["phase"]): s for s in summary}
    year = stats["ALL", "ALL", "pay"]
    spend = stats["ALL", "ALL", "spend"]
    year_last = stats["2020-11-30", "ALL", "pay"]
    last_payout = next(r for r in evidence if r["pay_close"] == "2020-12-30")
    sample = next(r for r in evidence if r["signals_missed"] == 2 and r["symbol"] == "CAG")
    shifted = year["shifted_non_session"]
    count_keys = f"{year['registered'] + year['no_source_row']:,}".replace(",", " ")
    missed = {r["signals_missed"]: r["events"] for r in hist if r["activity"] == "ALL"}
    without_signal = sum(r["signals_missed"] == 0 and r["first_eligible_signal"] == "OUTSIDE_SIGNALS" for r in evidence)
    labels = {"ALL": "Все", "ACTIVE": "Активные", "OTHER": "Остальные"}
    rows = []
    for group, label in labels.items():
        p, s = stats["ALL", group, "pay"], stats["ALL", group, "spend"]
        rows.append(f"| {label} | {p['positive_rights']} | {p['censored']} / {s['censored']} | "
                    f"{pretty(p['completed_mean_sessions'])} | {pretty(p['mean_30_lower'])}–{pretty(p['mean_30_upper'])} | "
                    f"{pretty(s['mean_30_lower'])}–{pretty(s['mean_30_upper'])} |\n")
    appendix = ""
    if edited and terminal:
        evidence_limit = next(r for r in edited if r["case"] == "FALSE_NO_SOURCE_ROW")
        holder = next(r for r in terminal if r["model"] == "E")
        example = pretty(Fraction(holder["amount_micro"], 1_000_000))
        appendix = f"""
На искусственном стенде право в 3,50 USD сохраняется после продажи семи акций и погашается при нулевой оставшейся позиции. У денежного контроля на том же событии начисляется ноль. На конец стенда у E открыто право на {example} USD. Удаление события вместе со строкой покрытия блокируется. Если вместо удаления заявить ложное отсутствие события, структурная проверка вернет {evidence_limit['status']}, а независимый хеш исходного среза выявит подмену. Это проверка учета на вымышленных состояниях. Сравнение доходности E и C на рынке из нее не следует
"""
    return f"""# Сколько времени дивидендное право остается вне кассы

По календарю США 2020 года сверены {count_keys} ключей «сессия и выпуск». Реестр содержит {year['registered']} записи о событиях. Для {year['positive_rights']} положительных прав поддержаны плановые сроки и суммы. В описи {year['zero_rights']} подтвержденных нулевых ставок и {year['unknown_terms']} событий с неизвестными условиями. Каждое положительное право имеет одинаковый вес. Активность выпуска берется на сигнале окна, в котором возникло право. Фактическое владение этими бумагами не предполагается

![Границы среднего срока](figure.svg)

## Срок в требованиях и срок до расходования

Отсчет начинается на дате ex. Нулевой срок до закрытия выплаты означает погашение на закрытии той же сессии. Плановая неторговая дата переносится на ближайшее торговое закрытие. Таких переносов {shifted}. Свободной для сделок сумма становится к следующему открытию. Расчет относится к условному календарю выплаты, фактическое брокерское зачисление и полномочия тратить средства остаются неизвестными

| Выпуски | Положительные права | За границей наблюдения, выплата / открытие | Среднее до выплаты по завершенным, сессии | Границы среднего до выплаты при пределе 30, сессии | Границы среднего до открытия при пределе 30, сессии |
| --- | ---: | ---: | ---: | ---: | ---: |
{''.join(rows)}
У {year['censored']} прав выплаты выходят за конец календаря, у {spend['censored']} прав не видно открытия, когда деньги становятся доступными. Например, у {last_payout['symbol']} право погашается по модели 30 декабря. Первого открытия после выплаты в описи нет, а в единицах сессий до расходования требуется еще один шаг

Для каждого права длительность ограничена 30 сессиями. Если от возникновения права до 30 декабря прошло c сессий и выплата еще впереди, нижняя граница ограниченного срока равна min(30, c + 1) для закрытия выплаты и min(30, c + 2) для первого открытия. Верхняя граница для обеих величин равна 30. Средние получены делением суммы границ на число положительных прав с известными условиями, без восстановления будущего календаря и без предположения о распределении сроков

В декабрьском окне доступны только {year_last['completed']} закрытий выплат из {year_last['positive_rights']} прав. Среднее по завершенным равно {pretty(year_last['completed_only_mean_30'])} сессий. Для всех прав в этом окне среднее ограниченное 30 сессиями лежит между {pretty(year_last['mean_30_lower'])} и {pretty(year_last['mean_30_upper'])}. Отбор только завершенных здесь занижает даже нижнюю границу. По всему году среднее по завершенным {pretty(year['completed_only_mean_30'])} попадает внутрь интервала, поэтому знак смещения по всей панели не определяется

## Какие сигналы проходят до выплаты

Один сигнал проходит с открытым требованием у {missed[1]} прав, два сигнала - у {missed[2]} прав. Из {missed[0]} прав без пропущенных сигналов {missed[0] - without_signal} погашаются к ближайшему сигналу, а у {without_signal} следующего сигнала в описи нет. Например, право {sample['symbol']} с датой ex 30 октября еще открыто на закрытиях 30 октября и 30 ноября. Условная выплата приходится на {int(sample['pay_close'][8:])} декабря, деньги доступны на открытии {int(sample['spend_open'][8:])} декабря. Выплата в дату сигнала уже входит в его закрытую кассу для следующего пакета

{appendix}"""


def draw(summary, out):
    pick = {(r["window_signal"], r["phase"]): r for r in summary if r["activity"] == "ALL"}
    items = [
        ("Все окна, до закрытия выплаты", pick["ALL", "pay"]),
        ("Все окна, до первого открытия", pick["ALL", "spend"]),
        ("Декабрь, до закрытия выплаты", pick["2020-11-30", "pay"]),
    ]
    graphic = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox="0 0 920 326",
                         attrib={"role": "img", "aria-labelledby": "title desc", "font-family": "system-ui, sans-serif"})
    ET.SubElement(graphic, "title", id="title").text = "Влияние правого цензурирования на среднее время ожидания"
    ET.SubElement(graphic, "desc", id="desc").text = "Линия показывает границы среднего, точка показывает среднее только по завершенным наблюдениям"

    def add(tag, **attributes):
        return ET.SubElement(graphic, tag, {k.replace("_", "-"): str(v) for k, v in attributes.items()})

    def label(x, y, value, size=17, weight=400):
        add("text", x=x, y=y, font_size=size, font_weight=weight, fill="#192c40").text = value

    def x_pos(value):
        return 355 + int(decimal(value) * 454 / waits.CAP)

    add("rect", width=920, height=326, fill="#ffffff")
    label(30, 39, "Среднее время ожидания средств", 26, 700)
    label(30, 66, "Сессии, горизонт ограничен 30", 17)
    for value in range(0, waits.CAP + 1, 5):
        x = x_pos(value)
        add("line", x1=x, x2=x, y1=102, y2=244, stroke="#dce4ed", stroke_width=1)
        label(x - 6, 267, str(value), 14)
    for y, (name, row) in zip((123, 172, 221), items, strict=True):
        label(30, y + 6, name, 16, 600)
        lo, hi = x_pos(row["mean_30_lower"]), x_pos(row["mean_30_upper"])
        add("line", x1=lo, x2=hi, y1=y, y2=y, stroke="#118067", stroke_width=7, stroke_linecap="round")
        add("circle", cx=x_pos(row["completed_only_mean_30"]), cy=y, r=6, fill="#9b3d25", stroke="#ffffff", stroke_width=1)
        label(821, y + 5, f"{pretty(row['mean_30_lower'])}–{pretty(row['mean_30_upper'])}", 14)
    add("line", x1=33, x2=68, y1=296, y2=296, stroke="#118067", stroke_width=6, stroke_linecap="round")
    label(81, 302, "Границы среднего", 15)
    add("circle", cx=257, cy=297, r=6, fill="#9b3d25")
    label(275, 302, "Среднее только по завершенным", 15)
    (out / "figure.svg").write_bytes(ET.tostring(graphic, encoding="utf-8") + b"\n")


def static_analysis(root, out, status):
    common = module("r58_static_calendar", rights.HQ / "r58/common.py")
    try:
        evidence, coverage, signals = waits.calendar_report(root, common, rules)
    except common.Stop as err:
        raise rules.ContractError("STOP", "R25", str(err)) from err
    summary = waits.summarize(evidence, coverage, signals)
    hist, missed, per_signal = waits.distributions(evidence, signals)
    for name, rows in (("rights_calendar", evidence), ("coverage_check", coverage), ("wait_summary", summary),
                       ("wait_distribution", hist), ("signals_missed", missed), ("by_decision", per_signal)):
        write_table(out, name, rows)
    status.update(static_status="OK", dates=len(coverage), windows=len(signals),
                  coverage_keys=sum(r["coverage_keys"] for r in coverage), registered_events=len(evidence),
                  unresolved_terms=sum(r["scope"] == "UNKNOWN_TERMS" for r in evidence))
    return summary, evidence, missed


def practice_analysis(out, status):
    flows, by_window, terminal = demo.examples(rights.practice, rights.process, rules)
    altered = demo.tamper_checks(rights.practice, rights.process)
    for name, rows in (("practice_flows", flows), ("practice_windows", by_window), ("practice_terminal", terminal),
                       ("coverage_tamper", altered)):
        write_table(out, name, rows)
    status.update(practice_status="OK",
                  practice_sessions={m: sum(r["sessions"] for r in by_window if r["model"] == m) for m in ("E", "C")})
    return altered, terminal


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = dict(revision=REVISION, static_status="UNKNOWN", practice_status="UNKNOWN", strict_gate="STOP",
                  annual_attempt="EXHAUSTED", new_run="NOT_GRANTED", market_comparison_e_c="UNKNOWN",
                  actual_payment="UNKNOWN", actual_spendability="UNKNOWN", issues=[])
    try:
        rules.require(root.resolve() == rights.ROOT, "root", "REPOSITORY_ROOT_MISMATCH")
        status["input_manifest_sha256"] = pins(root)
    except rules.ContractError as err:
        status["verification_status"] = err.status
        status["issues"].append(dict(err.issue, part="INPUT"))
    else:
        results = {}
        for part, execute in (("static", lambda: static_analysis(root, out, status)),
                              ("practice", lambda: practice_analysis(out, status))):
            try:
                results[part] = execute()
            except rules.ContractError as err:
                status[f"{part}_status"] = err.status
                status["issues"].append(dict(err.issue, part=part.upper()))
        if "static" in results:
            summary, evidence, missed = results["static"]
            prose = research_text(summary, evidence, missed, *results.get("practice", ([], [])))
            (out / "diploma.md").write_text(prose, encoding="utf-8")
            draw(summary, out)
    finally:
        (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return status


if __name__ == "__main__":
    status = run(Path(sys.argv[1]), Path(sys.argv[2]))
    if status["static_status"] != "OK" or status["practice_status"] != "OK":
        raise SystemExit(1)
