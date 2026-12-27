"""Повтор диагностики начисленных прав по сохраненным оценкам 2020 года"""

import csv
import hashlib
import json
import sys
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
SHARED = f"{HQ}/r68/shared"
BOUNDARY = f"{HQ}/r67/year3/record/record"
REVISION = "25d76b8e8e760ef5231ff916e05be01f41d5e37e"
ANNUAL = "fba6f05fbe67b1d51834559d9e3a492edd50eb5a"


def load_adapter():
    spec = spec_from_file_location("r68_sol_3_adapter", HERE / "adapter.py")
    implementation = module_from_spec(spec)
    spec.loader.exec_module(implementation)
    return implementation


rights = load_adapter()


def pins(root):
    manifest = HERE / "inputs.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        path = root / relative
        rights.need(path.is_file() and not path.is_symlink(), relative, "MISSING_PINNED_FILE", rights.U)
        rights.need(hashlib.sha256(path.read_bytes()).hexdigest() == digest, relative, "PINNED_HASH_MISMATCH")
    return hashlib.sha256(manifest.read_bytes()).hexdigest()


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        header = reader.fieldnames or []
        data = list(reader)
        rights.need(header and len(header) == len(set(header))
                    and all(None not in row and None not in row.values() for row in data), path.name, "INVALID_CSV")
        return data


def write_table(out, name, data):
    if not data:
        return
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as dest:
        writer = csv.DictWriter(dest, fieldnames=list(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def inputs(root):
    return [read(root / SHARED / f"{n}.csv") for n in ("accounts", "lots", "orders", "dividends")] + [
        json.loads((root / BOUNDARY / f"{n}.json").read_text(encoding="utf-8")) for n in ("nominal_boundary", "measures")
    ]


def verified_summary(tables):
    books = tables["books"]
    earned = sum(x["earned_rows"] for x in books)
    paid = sum(x["paid_rows"] for x in books)
    zero_earned = sum(x["earned_zero_rows"] for x in books)
    zero_paid = sum(x["paid_zero_rows"] for x in books)
    positives = sum(x["depends_on_scenario"] for x in tables["scenario_uses"])
    checks = len(tables["daily_rights_check"])
    rights.need((earned, paid, zero_earned, zero_paid, checks, positives, len(tables["scenario_uses"]))
                == (420, 379, 311, 276, 756, 6, 9), "counts", "PINNED_ROW_COUNT_MISMATCH")
    return dict(earned=earned, paid=paid, earned_zero=zero_earned, paid_zero=zero_paid, checked_closes=checks,
                positive_conditional_uses=positives, conditional_combinations=len(tables["scenario_uses"]),
                positive_open_rights=len(tables["open_rights"]))


def usd(micro, places=3):
    fraction = Fraction(micro) / rights.MICRO
    with localcontext() as ctx:
        ctx.prec = 40
        value = (Decimal(fraction.numerator) / Decimal(fraction.denominator)).quantize(Decimal(1).scaleb(-places),
                                                                                       rounding=ROUND_HALF_UP)
        return f"{value:,.{places}f}".replace(",", " ").replace(".", ",")


def label_pair(pair):
    return pair.replace("-", "−")


def section(tables):
    per_book = []
    for row in tables["books"]:
        per_book.append(f"| {row['model']} | {usd(row['accrued_micro'])} | {usd(row['paid_micro'])} | "
                        f"{usd(row['open_micro'])} | {usd(row['avg_pending_micro'], 2)} |\n")
    envelopes = []
    timing = []
    for row in tables["pairs"]:
        bounds = [f"от {usd(row[k+'_lo_micro'])} до {usd(row[k+'_hi_micro'])}" for k in ("common", "independent")]
        envelopes.append(f"| {label_pair(row['pair'])} | {usd(row['accrued_gap_micro'])} | "
                         f"{usd(row['scenario_accrued_gap_micro'])} | {usd(row['excluding_scenario_accrued_gap_micro'])} | "
                         f"{bounds[0]} | {bounds[1]} |\n")
        count = len(row["months_with_strict_flip"].split()) if row["months_with_strict_flip"] != "NONE" else 0
        timing.append(f"| {label_pair(row['pair'])} | {usd(row['paid_gap_micro'])} | {usd(row['timing_error_micro'])} | "
                      f"{usd(row['max_abs_month_error_micro'])} | {row['max_error_month']} | {count} |\n")
    bm = next(row for row in tables["pairs"] if row["pair"] == "B-M")
    dec = next(row for row in tables["months"] if row["pair"] == "B-M" and row["month"] == "2020-12")
    example = next(r for r in tables["rights"] if (r["model"], r["origin"], r["security_id"]) ==
                   ("B", "2020-06-12", "CUSIP.58933Y105"))
    in_dec = {r["model"]: r["open_micro"] for r in tables["scenario_uses"] if r["origin"] == "2020-12-14"}
    return f"""# Дивидендные права, выплаты и разница счетов за 2020 год

На условном участке по 30 декабря сверены 756 закрытий трех счетов. B и H обозначают Келли с бустингом и с историческим прогнозом, M - календарный Марковиц. Право начисляется на входящее количество на дату ex. Погашение переводит ту же сумму из требований в кассу на закрытии платежа. Для каждого дня остаток прав равен предыдущему остатку плюс начисления минус погашения. Средняя сумма в ожидании равна сумме остатков после каждого из 252 торговых закрытий одной книги, деленной на 252. Незавершенные права учитываются до 30 декабря включительно

| Книга | Начислено, USD | Погашено, USD | Открыто на 30.12, USD | Среднее в ожидании, USD |
| --- | ---: | ---: | ---: | ---: |
{''.join(per_book)}
Нулевая строка о начислении означает известную нулевую сумму. Отсутствие начисления по неподтвержденному условию у книги без позиции учитывается отдельно. Например, у B на 138 акций MRK 12 июня возникает условное право на {usd(example['claim_micro'], 2)} USD. Полный выход приходится на 1 июля. Выручка продажи освобождается на открытии 7 июля, дивиденд поступает в модельную кассу после сделок того же дня. Деньги доступны с открытия 8 июля при нулевой позиции. Реальное зачисление и расходуемость неизвестны

## Сколько меняют три условных события

Шесть из девяти сочетаний счета и события зависят от дополнительных условий при положительном количестве. В двух случаях декабрьское право MRK остается открытым. У H это {usd(in_dec['H'], 2)} USD, у M {usd(in_dec['M'], 2)} USD с плановой датой 8 января 2021 года. Эти суммы входят в начисление отчетного года

Пусть c - парная разница начислений после арифметического исключения трех событий, d_j - парная разница по событию j при исходной ставке. Для каждой пары разница прав равна c + Σ d_j x_j. Один x_j применяется к обеим книгам, его диапазон от нуля до двух. При общем множителе x_1 = x_2 = x_3 границы дает подстановка 0 и 2. При раздельных множителях минимум достигается на 2 для отрицательных d_j и на 0 для положительных. Максимум достигается обратным назначением. Все суммы вычислены на сохраненных количествах

| Пара | Начисления, USD | Вклад трех событий, USD | Остальные права, USD | Общий множитель, USD | Раздельные множители, USD |
| --- | ---: | ---: | ---: | ---: | ---: |
{''.join(envelopes)}
В B−M три события дают {usd(bm['scenario_accrued_gap_micro'])} USD и уменьшают отрицательный вклад остальных прав. Коэффициенты по датам 12 июня, 8 октября и 14 декабря равны +84,180, +21,320 и −92,950 USD. Точное максимальное значение достигается при назначении 2, 2, 0. Ни одна допустимая комбинация не меняет годовой знак дивидендной части ни в одной из трех пар. Раздельное варьирование шире общего, когда вклады событий имеют разные знаки

## Что меняет учет по кассе

Разность «погашено минус начислено» равна открытому остатку в начале месяца минус остаток на закрытии месяца. Для пар берется разность этих изменений между книгами. В декабре B−M по праву составляет {usd(dec['accrued_gap_micro'])} USD, по выплатам {usd(dec['paid_gap_micro'])} USD. Разница {usd(dec['payment_error_micro'])} USD - наибольшая по абсолютной величине среди трех пар и 12 месяцев

| Пара | Годовая разность выплат, USD | Отклонение от начислений, USD | Максимум абсолютного месячного отклонения, USD | Месяц максимума | Месяцев со строгой сменой знака |
| --- | ---: | ---: | ---: | --- | ---: |
{''.join(timing)}
Для разложения стоимости используется дата возникновения права. Дата погашения определяет доступность кассы в условной модели. Границы чувствительности описывают один компонент сохраненного пути и оставляют исходные даты, цены и объемы фиксированными. Они не устанавливают результат новых решений или реального зачисления
"""


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = dict(revision=REVISION, annual_source_revision=ANNUAL, static_status=rights.U, strict_gate="STOP",
                  new_path="NOT_GRANTED", mode="PLAN_CLOSE_3", actual_payment=rights.U, actual_spendability=rights.U, issues=[])
    try:
        rights.need(root.resolve() == HERE.parents[4], "root", "REPOSITORY_ROOT_MISMATCH")
        status["input_manifest_sha256"] = pins(root)
        manifest = json.loads((root / SHARED / "manifest.json").read_text(encoding="utf-8"))
        rights.need(manifest["annual"] == ANNUAL, "manifest", "ANNUAL_REVISION_MISMATCH")
        result = rights.analyze(*inputs(root))
        status.update(static_status=result["status"], issues=result["issues"])
        for name, table in result["tables"].items():
            write_table(out, name, table)
        if result["status"] == "OK":
            status["summary"] = verified_summary(result["tables"])
            (out / "section.md").write_text(section(result["tables"]), encoding="utf-8")
    except rights.Issue as err:
        status["static_status"] = err.status
        status["issues"].append(err.row)
    finally:
        (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return status


if __name__ == "__main__":
    status = run(Path(sys.argv[1]), Path(sys.argv[2]))
    if status["static_status"] != "OK":
        raise SystemExit(1)
