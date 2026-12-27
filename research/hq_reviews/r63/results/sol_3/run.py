"""Статическая сверка кассы и выпуск материалов для эмпирической главы"""

import csv
import hashlib
import importlib.util
import json
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
REVISION = "b39739e74720a76465a966dc9273f1973b9159bd"
END = "2020-04-30"
ROLE_PATH = "research/hq_reviews/r63"
MICRO = 1_000_000


def load_adapter():
    spec = importlib.util.spec_from_file_location("r63_sol3_adapter", HERE / "adapter.py")
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    return adapter


cash = load_adapter()


def pins(root):
    manifest = HERE / "inputs.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        path = root / relative
        cash.need(path.is_file() and not path.is_symlink(), relative, "MISSING_PINNED_FILE", "UNKNOWN")
        cash.need(hashlib.sha256(path.read_bytes()).hexdigest() == digest, relative, "PINNED_HASH_MISMATCH")
    return hashlib.sha256(manifest.read_bytes()).hexdigest()


def write_table(out, name, rows):
    if not rows:
        return
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def usd(micro, places=2):
    dollars = (Decimal(micro) / MICRO).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return f"{dollars:,.{places}f}".replace(",", " ").replace(".", ",")


def nav_counterexample():
    cash_now, pending, rights, shares = 1_500 * MICRO, 5_000 * MICRO, 500 * MICRO, 93_000 * MICRO
    mark, limit, quantity = 10_000, 10_500, 50
    reserve = quantity * limit * (cash.CENT + cash.FEE)
    debit = quantity * mark * (cash.CENT + cash.FEE)
    return dict(scope="SYNTHETIC_ONLY", nav_micro=cash_now + pending + rights + shares, equity_micro=shares,
                available_cash_micro=cash_now, pending_micro=pending, rights_micro=rights, order_shares=quantity,
                buy_limit_cents=limit, price_at_execution_cents=mark, reserve_micro=reserve,
                reserve_margin_micro=cash_now - reserve, execution_debit_micro=debit, execution_margin_micro=cash_now - debit)


def main_witness(result):
    stages = result["summary"]["stress"]["joint_first_equal"]
    reserve_lag, exec_lag = stages["RESERVE"], stages["EXECUTION"]
    rows = result["rows"]["witness"]
    same = {(r["model"], r["phase"]): r for r in rows if r["sale_lag"] == r["div_lag"] == reserve_lag}
    later = {r["model"]: r for r in rows if r["sale_lag"] == r["div_lag"] == exec_lag and r["phase"] == "EXECUTION"}
    return reserve_lag, exec_lag, same, later


def diagram(result, out):
    lag, _, same, _ = main_witness(result)
    items = [same["H", "RESERVE"], same["H", "EXECUTION"]]
    svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox="0 0 960 382",
                     attrib={"role": "img", "aria-labelledby": "title desc", "font-family": "system-ui, sans-serif"})
    ET.SubElement(svg, "title", id="title").text = "Разница между резервом и списанием по одному пакету"
    ET.SubElement(svg, "desc", id="desc").text = (
        "В сценарии общей задержки на 16 сессий резерв не обеспечен 28 февраля. "
        "Перед исполнением 2 марта той же суммы выручки хватает для условного списания сохраненных покупок."
    )

    def add(tag, **attributes):
        return ET.SubElement(svg, tag, {key.replace("_", "-"): str(value) for key, value in attributes.items()})

    def text(x, y, value, size=17, fill="#192638", weight=400):
        add("text", x=x, y=y, font_size=size, fill=fill, font_weight=weight).text = value

    def bar(y, amount, color):
        add("rect", x=183, y=y - 16, width=amount * 566 // scale, height=20, rx=4, fill=color)
        text(770, y, usd(amount), 17, color, 650)

    add("rect", width=960, height=382, fill="#ffffff")
    text(32, 38, "Касса Келли с историей перед мартовским пакетом", 25, weight=700)
    text(32, 66, f"Обе задержки по {lag} сессий. Суммы в USD", 17)
    scale = ((max(max(r["stressed_available_micro"], r["required_micro"]) for r in items) + 10_000 * MICRO - 1)
             // (10_000 * MICRO)) * 10_000 * MICRO
    for i in range(6):
        x = 183 + i * 566 // 5
        add("line", x1=x, x2=x, y1=109, y2=311, stroke="#dce4ed", stroke_width=1)
        text(x - 10, 333, usd(scale * i // 5, 0), 13, "#3d5167")
    for item, top, caption in zip(items, (110, 228), ("28 февраля, резерв по лимитам", "2 марта, условное списание"), strict=True):
        text(32, top, caption, 17, weight=700)
        text(32, top + 36, "Доступно")
        text(32, top + 71, "Требуется")
        bar(top + 36, item["stressed_available_micro"], "#136658")
        bar(top + 71, item["required_micro"], "#994329")
    text(32, 363, "Списание показано для сохраненного пакета после отказа в резерве", 15, "#3d5167")
    (out / "figure.svg").write_bytes(ET.tostring(svg, encoding="utf-8") + b"\n")


def diploma(result, example):
    reserve_lag, exec_lag, same, later = main_witness(result)
    reserve, execution = same["H", "RESERVE"], same["H", "EXECUTION"]
    package = next(r for r in result["rows"]["packages"] if r["model"] == "H" and r["signal"] == reserve["signal"])
    sales = [r for r in result["rows"]["witness_receipts"] if
             (r["model"], r["phase"], r["sale_lag"], r["div_lag"], r["kind"]) == ("H", "RESERVE", reserve_lag, reserve_lag, "SALE")]
    div_only = next(r for r in result["rows"]["full_hold"] if
                    (r["scope"], r["stage"], r["sale_lag"], r["div_lag"]) == ("ALL", "BOTH", 0, cash.HOLD))
    table = "".join(
        f"| {m} | {usd(-same[m, 'RESERVE']['margin_micro'])} | {usd(same[m, 'EXECUTION']['margin_micro'])} | "
        f"{usd(-later[m]['margin_micro'])} |\n" for m in cash.MODELS
    )
    return f"""# Когда капитал не обеспечивает новый пакет

Четыре сохраненных решения трех портфелей дают 12 проверок резервирования и списания на 83 торговых переходах. Продажа создает требование в размере цены закрытия за вычетом комиссии. Продажи по сохраненному контракту освобождаются на первом открытии строго после T+2. Дивиденды попадают в кассу после сделок на модельном закрытии выплаты. Поступление на закрытии сигнала входит в кассу для следующего пакета

На каждом резервировании сравниваются свободные деньги со стоимостью поданных покупок по лимитам, включая 3 б.п. комиссии. Перед списанием добавляется выручка, освобожденная к открытию сессии, и требуется только стоимость исполненных покупок с комиссией. Номинал новых продаж и дивиденды после исполнения этого дня не финансируют списание. Денежная сверка по каждому закрытию подтверждает обе компоненты учета. Касса вместе с незавершенными расчетами равна исходной кассе плюс накопленная чистая выручка и выплаты, за вычетом накопленной полной стоимости покупок

При задержке каждого вида поступлений вычитается только та сумма, которая уже была доступна к проверяемому моменту по исходной схеме и еще не доступна по новой. Каждая добавленная сессия может только уменьшить или сохранить кассу при фиксированном пакете. Допустимые пары для всех трех книг одинаковы. Выручку можно задержать на 0–{reserve_lag-1} сессий при любом сдвиге выплат от 0 до 83 и даже при полном удержании выплат. Задержка выручки на {reserve_lag} сессий становится достаточной для дефицита на 28 февраля без задержки выплат. Если рассматривать только условное списание сохраненных покупок, граница сдвига выручки проходит между {exec_lag-1} и {exec_lag} сессиями. При полном удержании одних дивидендов минимальный запас среди всех проверок составляет {usd(div_only['min_margin_micro'], 6)} USD

| Книга | Дефицит резерва 28.02 при обоих лагах {reserve_lag}, USD | Диагностический запас 02.03 при обоих лагах {reserve_lag}, USD | Диагностический дефицит 02.03 при обоих лагах {exec_lag}, USD |
| --- | ---: | ---: | ---: |
{table}
У Келли с историей чистая выручка от {len(sales)} продаж 3 февраля составила {usd(reserve['sale_loss_micro'], 6)} USD. Расчет T+2 приходится на 5 февраля, исходное освобождение на 6 февраля. При сдвиге на {reserve_lag} сессий эта сумма освобождается на открытии 2 марта. На сигнале 28 февраля из-за двух задержек свободно {usd(reserve['stressed_available_micro'], 6)} USD при требовании {usd(reserve['required_micro'], 6)} USD. К исполнению свободно {usd(execution['stressed_available_micro'], 6)} USD при списании {usd(execution['required_micro'], 6)} USD. Из {usd(package['unused_reserve_micro'], 6)} USD неиспользованного резерва {usd(package['unfilled_buy_reserve_micro'], 6)} USD приходится на отказанные покупки, еще {usd(package['filled_price_saving_micro'], 6)} USD на разницу между лимитом и ценой исполнения

![Доступная сумма и потребность в деньгах](figure.svg)

В искусственном примере капитал {usd(example['nav_micro'])} USD включает {usd(example['pending_micro'])} USD выручки к расчету и {usd(example['rights_micro'])} USD требований. Свободно {usd(example['available_cash_micro'])} USD. Покупка на 5% капитала по отметке создает резерв {usd(example['reserve_micro'], 3)} USD по лимиту. Если до исполнения поступлений нет, при той же отметке списание {usd(example['execution_debit_micro'])} USD тоже не обеспечено. Правило по проценту капитала требует отдельного ограничения по кассе

После первого недостатка резерва списания остаются диагностикой неизменных требований. Расчет использует собственные деньги каждой книги, сохраненные цены и поданные количества. Он не подтверждает историческое зачисление, фактическую доступность на брокерском счете или поведение стратегии после смены пакета
"""


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = dict(revision=REVISION, static_status="UNKNOWN", annual_attempt="EXHAUSTED", new_run="NOT_GRANTED",
                  annual_first_blocked="13/H/2020-04-30", strict_gate="STOP", actual_payment="UNKNOWN",
                  actual_spendability="UNKNOWN")
    try:
        cash.need(root.resolve() == cash.ROOT, "root", "REPOSITORY_ROOT_MISMATCH")
        status["input_manifest_sha256"] = pins(root)
        result = cash.analyze(root / ROLE_PATH / "fixed", END)
        status.update(static_status=result["status"], end=result["end"], issues=result["issues"], summary=result["summary"])
        for name, rows in result["rows"].items():
            write_table(out, name, rows)
        if result["status"] == "OK":
            q = result["summary"]
            cash.need((q["valuation_rows"], q["submitted_orders"], q["book_decisions"], q["rights_rows"]) == (252, 142, 12, 171),
                      "fixed", "PINNED_PANEL_COUNTS")
            example = nav_counterexample()
            write_table(out, "nav_counterexample", [example])
            (out / "diploma.md").write_text(diploma(result, example), encoding="utf-8")
            diagram(result, out)
    except cash.Issue as err:
        status["static_status"] = err.status
        status.setdefault("issues", []).append(err.detail)
    finally:
        (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return status


if __name__ == "__main__":
    status = run(Path(sys.argv[1]), Path(sys.argv[2]))
    if status["static_status"] != "OK":
        raise SystemExit(1)
