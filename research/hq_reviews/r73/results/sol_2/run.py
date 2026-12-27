"""Повтор искусственных проверок комиссии R73"""

import csv
import json
import sys
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import experiment as e
from adapter import Refusal, require


BASE = "2e37827873a9844e8678d87b75c321373ab1b54d"
SOURCE_BASE = "c2162facf06821a7fe9de02d1195776b2c275dd9"
HQ = "research/hq_reviews"
R73 = f"{HQ}/r73"
INVENTORY = f"{R73}/role.sha256"
PIN = "baebc86eeb552f5b52a0773d4509bd190c1475d8ec471ace0b23ca06cfcde87c"
RATES = (3, 10)


def read_input(root, name):
    try:
        return (root / name).read_bytes()
    except FileNotFoundError as error:
        raise Refusal("UNKNOWN", name, "Нет закрепленного входа") from error


def provenance(root):
    data = read_input(root, INVENTORY)
    require(sha256(data).hexdigest() == PIN, INVENTORY, "Изменился отпечаток описи")
    pins = {name: digest for digest, name in (line.split() for line in data.decode().splitlines())}
    checked = {INVENTORY: PIN}
    for path in (f"{R73}/assemble.py", f"{R73}/sources.sha256"):
        raw = read_input(root, path)
        digest = sha256(raw).hexdigest()
        require(pins.get(path) == digest, path, "Файл расходится с закрепленным отпечатком")
        checked[path] = digest
    sources = read_input(root, f"{R73}/sources.sha256")
    for line in sources.decode().splitlines():
        digest, name = line.split()
        path = f"{HQ}/{name}"
        require(pins.get(path) == digest, path, "Описи исходных программ расходятся")
        checked[path] = digest
    return checked


def verified_builds(assembly, temporary):
    try:
        bases = {bp: assembly.build(temporary / str(bp), bp) for bp in RATES}
        names = sorted(assembly.sources())
        result = []
        for name in names:
            left, right = (sha256((bases[bp] / name).read_bytes()).hexdigest() for bp in RATES)
            result.append({"source_path": name, "bp3_sha256": left, "bp10_sha256": right, "changed": int(left != right)})
        require({row["source_path"] for row in result if row["changed"]} == set(assembly.CHANGES) | {assembly.PROGRAM},
                "builds", "Набор замен отличается от семи ставок и описи")
        return bases, result
    except FileNotFoundError as error:
        raise Refusal("UNKNOWN", "builds", "Неполная опись исходных модулей") from error
    except ValueError as error:
        if isinstance(error, Refusal):
            raise
        raise Refusal("STOP", "builds", "Сборка не прошла проверку исходных байтов или состава") from error


def money_units(row, denom, names):
    output = dict(row)
    for name in names:
        value = row.get(f"{name}_micro")
        if value is not None:
            output[f"{name}_usd"] = format(Decimal(value) / 1_000_000, "f")
            output[f"{name}_over_initial"] = str(Fraction(value, denom))
    return output


def summaries(days):
    by_day, by_fill = [], []
    for bp, fixture in days.items():
        start, close = fixture["start"], fixture["closed"]
        end = close["account"]
        pending = end["unsettled"][0]
        row = {
            "bp": bp, "date": e.DAY, "initial_scale_micro": start["nav_micro"],
            "opening_cash_micro": start["cash_micro"], "cash_after_micro": end["cash_micro"], "pending_micro": pending["amount_micro"],
            "price_micro": close["price_micro"], "fee_micro": close["cost_micro"], "same_mark_nav_delta_micro": -close["cost_micro"],
            "close_nav_micro": end["nav_micro"], "nav_change_micro": end["nav_micro"] - start["nav_micro"],
            "settlement_date": e.T2, "first_available_open": pending["release"],
            "sale_usable_at_close_micro": 0, "sale_usable_at_t2_micro": 0, "sale_usable_at_release_micro": pending["amount_micro"],
        }
        by_day.append(money_units(row, start["nav_micro"], ("opening_cash", "cash_after", "pending", "price", "fee", "nav_change")))
        for order, (call, result) in zip(fixture["packet"]["orders"], fixture["receipt"]["settlements"], strict=True):
            fill = {"security_id": order["security_id"], **{key: value for key, value in call.items() if key != "op"},
                    **{key: value for key, value in result.items() if key != "status" and key != "cash_after_micro"},
                    "gross_micro": abs(call["filled"]) * call["price_cents"] * adapter.CENT_MICRO,
                    "cash_debit_micro": call["cash_micro"] - result["cash_after_micro"], "initial_scale_micro": start["nav_micro"]}
            by_fill.append(money_units(fill, start["nav_micro"], ("gross", "fee", "pending", "cash_debit", "nav_delta")))
    return by_day, by_fill


def fmt(micro, places=2):
    return format(Decimal(micro) / 1_000_000, f".{places}f").replace(".", ",")


def basis_points(micro, capital):
    return format(Decimal(10_000 * micro) / capital, ".6f").rstrip("0").rstrip(".").replace(".", ",")


def chapter(days, funding, attribution):
    case = {(r["bp"], r["case"], r["policy"]): r for r in funding}
    low, high, capped = (case[key] for key in ((3, "NO_RIGHT", "FIXED"), (10, "NO_RIGHT", "FIXED"), (10, "NO_RIGHT", "CAPPED")))
    exact_limit = Fraction(low["cash_at_signal_micro"], low["desired"] * low["limit_cents"]) - adapter.CENT_MICRO
    table = [
        "| Тариф, б.п. | Касса после покупки, USD | Чистая продажа к расчету, USD | Комиссия, USD | Переоценка, USD | Изменение NAV, USD |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in days:
        formats = [fmt(row[f"{f}_micro"]) for f in ("cash_after", "pending", "fee", "price", "nav_change")]
        table.append("| " + " | ".join([str(row["bp"]), *formats]) + " |")
    array = "\n".join(table)
    parts = {r["example"]: r for r in attribution if r["basis"] == "COMMON"}
    same, reduced = parts["SAME_QUANTITY"], parts["REDUCED_QUANTITY"]
    reduced_old = next(r for r in attribution if r["example"] == "REDUCED_QUANTITY" and r["basis"] == "OLD")
    return rf"""# Комиссия, лимитный резерв и проводки

Все примеры искусственные. Для цены исполнения $p$ в центах, исполненных $q$ акций и тарифа $b$ в б.п. расход равен $|q|pb$ микродолларов. Для покупки $m$ акций по верхнему лимиту $\ell$ обеспечение равно $m\ell(10000+b)$ микродолларов. При общей цене до и после сделки сумма свободной кассы, выручки к расчету и стоимости акций меняется на минус комиссию

## Условие подачи

Для цели в 10 акций отметка 100 USD дает лимит 105 USD. При свободных {fmt(low["cash_at_signal_micro"])} USD граница тарифа для полной подачи равна {exact_limit} б.п. Резерв составляет {fmt(low["full_reserve_micro"], 3)} USD при 3 б.п. и {fmt(high["full_reserve_micro"], 3)} USD при 10 б.п. Ставка 3 б.п. позволяет подать 10 акций, при 10 б.п. той же заявке не хватает {fmt(-high["margin_full_micro"])} USD. Фиксированная подача дает STOP, сокращенная дает {capped["filled"]} акций. Право на 0,55 USD повышает доступную кассу только в состоянии AVAILABLE. После этого резерв для 10 б.п. обеспечен в точности. На обеих ставках граница и сумма на 1 микродоллар выше проходят, сумма на 1 микродоллар ниже останавливает полный пакет [проверка резерва](funding.csv)

## Один срез проводок

На вымышленном счете куплены 10 акций, проданы 4 и отклонена еще одна покупка. Отказ записан с нулевой комиссией. Для продажи выручка за вычетом комиссии остается к расчету до открытия {e.RELEASE} после даты T+2 {e.T2}. Переоценка исходных четырех акций с 97 до 100 USD добавляет 12 USD. Комиссия показана отдельной колонкой [строки](fills.csv)

{array}

При 10 б.п. комиссия смешанного дня равна {fmt(days[1]["fee_micro"])} USD, или {basis_points(days[1]["fee_micro"], days[1]["initial_scale_micro"])} б.п. от начальных 2 388 USD этого счета. У прав и кассы в примере подачи другой знаменатель для сопоставления - 100 000 USD

## Тариф, количество и следующая отметка

Пусть $q_3$ и $q_{{10}}$ - исполненные покупки, $c$ - цена исполнения в центах, $p_1$ - следующая единая отметка. При одинаковой входящей кассе разность капитала 10 минус 3 б.п. в микродолларах

$$\Delta V=-7ck+c[3(q_3-k)-10(q_{{10}}-k)]+10000(q_{{10}}-q_3)(p_1-c)$$

Здесь $k$ задает базовое количество. На общей части $k=\min(q_3,q_{{10}})$ первая сумма измеряет рост тарифа, вторая - комиссии по лишним лотам, третья - эффект разного количества при переоценке. При 10 акциях в обеих книгах разница составляет {fmt(same["observed_delta_micro"])} USD. При сокращении до 9 акций и следующей цене 102 USD три вклада составляют {fmt(reduced["tariff_micro"])}, {fmt(reduced["quantity_fee_micro"])} и {fmt(reduced["revaluation_micro"])} USD. Вместе это {fmt(reduced["observed_delta_micro"])} USD, или {basis_points(reduced["observed_delta_micro"], e.SCALE_MICRO)} б.п. от 100 000 USD. При базе 10 акций первые два вклада равны {fmt(reduced_old["tariff_micro"])} и {fmt(reduced_old["quantity_fee_micro"])} USD, полная невязка равна 0 микродолларов [разложение](decomposition.csv)

## Проверки проводок

Сверка пакета R59 выявляет чужой тариф лимитного резерва. Дневной счет R58 и проверка сессии R59 отвергают ошибочную комиссию и пропуск отдельной строки отказа. Удаление и заявки, и соответствующего нулевого отказа может дать согласованные проводки и пройти эти проверки. Перенос срока чистой продажи на более раннюю будущую сессию также проходит проверку закрытия при согласованной подмене книги и записи исполнения. Исходная проверка календаря R58 отвергает такой срок. Независимый журнал связывает обе ситуации с сохраненными исходным пакетом и сроком [отказы](checks.csv)

Результат показывает денежный механизм до исполнения на заданных искусственных ценах. Частота изменения решения, остаток бюджета S01 и исход нового года UNKNOWN. Новый расчет портфельного счета NOT_GRANTED
"""


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_hashes(path, values):
    path.write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(values.items())), encoding="utf-8")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = {"base": BASE, "source_base": SOURCE_BASE, "synthetic_only": True, "optimizer_calls": 0, "portfolio_runs": 0,
              "yearly_admission": "NOT_GRANTED", "yearly_outcome": "UNKNOWN", "remaining_s01_budget": "UNKNOWN"}
    try:
        root = root.resolve()
        write_hashes(out / "inputs.sha256", provenance(root))
        assembly = e.load_module("assemble", root / R73 / "assemble.py")
        with TemporaryDirectory() as temp:
            bases, builds = verified_builds(assembly, Path(temp))
            versions = {bp: e.load_version(bases[bp], bp) for bp in RATES}
            examples = {bp: e.mixed_day(version) for bp, version in versions.items()}
            funding = [row for version in versions.values() for row in e.funding(version)]
            decomposed = e.decomposition(funding)
            checks = e.fault_checks(versions, examples)
            for bp, base in bases.items():
                require(assembly.verify(base, bp) == len(builds), f"builds/{bp}", "Изменился состав копии")
        days, fills = summaries(examples)
        funding_output = [money_units(row, e.SCALE_MICRO, ("cash_at_signal", "full_reserve", "margin_full", "actual_packet_reserve",
                                                         "fee", "cash_after", "cash_and_stock_at_close", "cash_and_stock_at_next"))
                          for row in funding]
        decomp_output = [money_units(row, e.SCALE_MICRO, ("tariff", "quantity_fee", "revaluation", "observed_delta", "residual"))
                         for row in decomposed]
        for name, rows in (("builds", builds), ("day", days), ("fills", fills), ("funding", funding_output),
                           ("decomposition", decomp_output), ("checks", checks)):
            write_csv(out / f"{name}.csv", rows)
        demo = {"op": "settle", "bp": 10, "sent": 10, "filled": 10, "limit_cents": e.LIMIT, "price_cents": e.MARK,
                "fee_micro": 1_000_000, "cash_micro": e.FREE + e.RIGHT_MICRO, "held": 0}
        write_json(out / "example.json", {"request": demo, "response": adapter.process(demo)})
        (out / "section.md").write_text(chapter(days, funding, decomposed), encoding="utf-8")
        status.update(status="OK", build_files=len(builds), changed_files=sum(r["changed"] for r in builds),
                      fault_verdicts=Counter(row["status"] for row in checks),
                      funding_verdicts=Counter(row["status"] for row in funding),
                      max_decomposition_residual_micro=max(abs(row["residual_micro"]) for row in decomposed))
    except Refusal as error:
        status.update(error.response)
        (out / "section.md").write_text(f"# Проводки R73\n\n{status['status']} {status['reason']}\n", encoding="utf-8")
    write_json(out / "status.json", status)
    write_hashes(out / "output.sha256", {path.name: sha256(path.read_bytes()).hexdigest() for path in out.iterdir()})
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    result = run(Path(sys.argv[1]), Path(sys.argv[2]))
    print(result["status"], "SYNTHETIC_SETTLEMENT", "YEAR_NOT_GRANTED")
    sys.exit(0 if result["status"] == "OK" else 1)
