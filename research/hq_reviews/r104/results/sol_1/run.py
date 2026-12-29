"""Свод сдвигов учебной цели и воспроизводимый фрагмент для ВКР"""

import csv
import json
import sys
from decimal import Decimal
from fractions import Fraction
from hashlib import file_digest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from study import CLAIM, CASH, MONTHS, START_OLD, analyze, hold_boundary, read_signals


REVISION = "abe9b4b8effe32f02f5b290f4a19a17b3858c54e"
SOURCE = Path("research/hq_reviews/r104/shared/signal.csv")
MANIFEST = SOURCE.parent.parent / "sol_1.sha256"
TABLES = {
    "baseline": ("month", "h", "mark_a", "mark_b", "nav_micro"),
    "price_sensitivity": ("month", "h", "moved_asset", "shock", "direction"),
    "price_summary": ("moved_asset", "shock", "direction", "n", "changed"),
    "price_bounds": ("month", "h", "moved_asset", "mark_cents"),
    "claim_sensitivity": ("month", "h", "claim_micro", "cash_micro", "nav_micro"),
    "call_examples": ("case", "month", "h", "mark_a", "mark_b", "nav_micro"),
}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def csv_out(path, rows, columns):
    if rows:
        columns = (*columns, *(field for field in rows[0] if field not in columns))
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def json_number(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def claim_summary(rows, bases):
    changed = [r for r in rows if r["delta_order_a"] or r["delta_order_b"]]
    neutral_first = next((r for r in changed if r["h"][0] == "N" and r["delta_order_a"]), None)
    held = [r for r in rows if r["h"][0] == "N"]
    lowest = min(held, key=lambda row: bases[row["month"]]["mark_a"], default=None)
    return dict(
        changed_rows=len(changed), changed_fraction=Fraction(len(changed), len(rows)),
        changed_a=sum(r["delta_order_a"] != 0 for r in rows), changed_b=sum(r["delta_order_b"] != 0 for r in rows),
        both_changed=sum(bool(r["delta_order_a"] and r["delta_order_b"]) for r in rows),
        neutral_a_rows=len(held), neutral_a_changed=sum(r["delta_order_a"] != 0 for r in held),
        neutral_a_holds_base=sum(bases[r["month"]]["target_a"] == START_OLD[0] for r in held),
        neutral_a_holds_with_claim=sum(r["target_a"] == START_OLD[0] for r in held),
        total_delta_order_a=sum(r["delta_order_a"] for r in rows), total_delta_order_b=sum(r["delta_order_b"] for r in rows),
        gross_delta_micro=sum(r["gross_delta_micro"] for r in rows),
        first_changed=changed[0] if changed else None, first_neutral_a_changed=neutral_first,
        lowest_neutral_a_mark=bases[lowest["month"]]["mark_a"] if lowest else None,
        lowest_neutral_a_hold=lowest,
        neutral_a_hold_through_base_cents=hold_boundary(0), neutral_a_hold_through_claim_cents=hold_boundary(CLAIM),
    )


def summarize(repo, result):
    bases = {r["month"]: r for r in result["baseline"]}
    crossing = next((r for r in result["price_sensitivity"] if r["cross_changed"]), None)
    return dict(
        revision=REVISION, input_manifest_sha256=digest(repo / MANIFEST), signal_sha256=digest(repo / SOURCE),
        python="CPython 3.13.2",
        model="M", signal_code="h", independent_snapshots=len(MONTHS), initial_old=START_OLD,
        cash_micro=CASH, additional_claim_micro=CLAIM,
        price_scenarios=result["price_summary"],
        first_cross_price_case=dict(base=bases[crossing["month"]], shocked=crossing) if crossing else None,
        first_price_bands=result["price_bounds"][:2],
        claims=claim_summary(result["claim_sensitivity"], bases),
        scope=dict(
            orders="BEFORE_CASH_LIMIT", market_run="STOP", market_months_run_in_r104=0,
            market_years_run_in_r104=0, actual_execution="UNKNOWN", actual_market_result="UNKNOWN",
        ),
    )


def percent(ratio):
    return f"{Decimal(100 * ratio.numerator) / Decimal(ratio.denominator):.2f}".replace(".", ",")


def usd(micro, places=2):
    value = Fraction(micro, 1_000_000)
    dec = Decimal(value.numerator) / Decimal(value.denominator)
    return f"{dec:,.{places}f}".replace(",", " ").replace(".", ",")


def chapter(result, info):
    amounts = [
        "| Сдвиг отметки | Изменилось пакетов | Доля | Своя, строк | Другая, строк | Абсолютный сдвиг своих / других акций | Изменение валового номинала, USD |",
        "| :--- | ---: | ---: | ---: | ---: | :---: | ---: |",
    ]
    for row in result["price_summary"]:
        sign = "+" if row["direction"] > 0 else "-"
        n = "1 цент" if row["shock"] == "CENT" else "10 б.п."
        label = f'{row["moved_asset"]} {sign}{n}'
        amounts.append(
            f'| {label} | {row["changed"]} | {percent(row["changed_share"])}%'
            f' | {row["own_changed"]} | {row["cross_changed"]}'
            f' | {row["own_abs_shares"]} / {row["cross_abs_shares"]} | {usd(row["gross_delta_micro"])} |'
        )
    claim = info["claims"]
    first = claim["first_changed"]
    neutral = claim["first_neutral_a_changed"]
    cross = info["first_cross_price_case"]
    most_price_changes = max(row["changed"] for row in result["price_summary"])
    extra_changes = claim["changed_rows"] - most_price_changes
    return f"""# Что меняет целую заявку Марковица при переоценке счета

## Цель до получения цены исполнения

При прежней доле u, целевой доле x, среднем сценарном изменении μ и генеральной дисперсии v вклад бумаги в учебный критерий Марковица равен μx−5vx²−f|x−u|, где f=3/10000. Независимость исключает ковариацию. Два потолка по 10% дают в сумме максимум 20%, поэтому общий предел 80% здесь не связывает бумаги

Для U и D средние равны 0,03 и −0,03, а дисперсия равна 0,0001. На U производная с учетом обеих сторон комиссии не ниже 0,0296, поэтому действует потолок. На D производная не выше −0,0297, поэтому цель равна нулю. На N среднее равно нулю, дисперсия равна 0,0004. При продаже производная равна f−10vx, при покупке −f−10vx. Поэтому точная цель N равна min(u, 1/10, f/(10v)) = min(u, 3/40). Произвольные положительные цены меняют u и перевод доли в целые акции. Условия на производные остаются теми же. Для N точное удержание возвращает исходное количество, а превышение порога ограничивает его, даже если исходная доля выше общего потолка. [Параметры учебной модели](../../../CONTRACT.md)

## Целочисленные границы при переоценке

Пусть c = 10 000 миллионных USD на цент, p текущая целая отметка в центах, k прежнее количество бумаги, R остальная часть NAV. При изменении p стоимость счета становится V(p)=R+ckp. Для U и ограничивающей ветви N положим α=1/10 и α=3/40 соответственно. Непрерывное количество равно

$$
z(p)=\\frac{{\\alpha V(p)}}{{cp}}=\\alpha k+\\frac{{\\alpha R}}{{cp}}
$$

Целое q сохраняется тогда и только тогда, когда q≤z(p)<q+1. Обозначим a=αk, b=αR/c. Для обычной ветви минимальная допустимая целая цена равна max(1, ⌊b/(q+1−a)⌋+1). При q>a максимальная цена равна ⌊b/(q−a)⌋, при q≤a верхней границы нет. Неравенство на q+1 строгое, поэтому касание этой границы дает следующую акцию. Для N при q=k достаточно z(p)≥k, так как прежнее количество есть потолок. В этом случае нижняя граница цены равна одному центу. Для D цель 0 при любой положительной отметке

У другой бумаги с неизменной отметкой pⱼ непрерывное количество становится zⱼ(p)=αⱼR/(cpⱼ)+αⱼkp/pⱼ. Для положительного наклона s и свободного члена d границы целой цены равны max(1,⌈(q−d)/s⌉) и ⌈(q+1−d)/s⌉−1. У удерживаемой N верхняя граница отсутствует. При k=0 результат другой бумаги постоянен. Пересечение двух диапазонов сохраняет весь пакет. [Границы по каждому сигналу](price_bounds.csv)

На январском срезе 1997 цель U по A равна 1 000 при отметках A от 999 до 1 000 центов включительно. При 1 001 центе NAV растет на 10 USD, а после округления цель A равна 999 и появляется заявка на продажу одной акции

## Восемь сдвигов на 300 независимых срезах

Каждый месяц берет код h, свободную кассу 90 000 USD и 1 000 прежних A, при нуле B и требований. NAV пересчитывается по переданным отметкам. Заявка до проверки кассы равна цели минус прежний остаток. Номинал в таблице складывает абсолютные суммы покупок и продаж по сигнальным отметкам. Суммарный сдвиг количества и номинала здесь описывает выборку независимых срезов

{chr(10).join(amounts)}

После округления половины вверх 10 б.п. дают один цент для A и два цента для B на всей ленте. Сдвиг A на один цент переоценивает NAV на 10 USD. Сдвиг B NAV не меняет при прежнем нулевом количестве. На срезе {cross["base"]["month"]} уменьшение цены A с {cross["base"]["mark_a"]} до {cross["shocked"]["mark_a"]} центов сохраняет продажу 1 000 A, а покупка B меняется с {cross["base"]["order_b"]} до {cross["shocked"]["order_b"]} акций. Валовой номинал пакета уменьшается на {usd(-cross["shocked"]["gross_delta_micro"])} USD, из которых 10 USD дает переоценка продажи A, а {usd(-cross["shocked"]["cross_gross_delta_micro"])} USD дает уменьшение заявки B. [Разложение изменения номинала](price_sensitivity.csv) [Счетчики и точные доли](price_summary.csv)

## Непогашенное требование и следующий лот

Для нейтральной A с прежними 1 000 акциями точное удержание эквивалентно 37ckp≤3(C+R), где C свободная касса, R требование по номиналу. При 90 000 USD порог равен {claim["neutral_a_hold_through_base_cents"]} цента. С требованием 422,88 USD порог поднимается до {claim["neutral_a_hold_through_claim_cents"]} цента. В целых центах это 729 и 733 соответственно. На 100 срезах с N по A минимальная отметка равна {claim["lowest_neutral_a_mark"]} центам. Для удержания на этой отметке нужно требование {usd(claim["lowest_neutral_a_hold"]["neutral_a_hold_exact_micro"])} USD. На отдельных учебных отметках 729 и 730 центов цели без требования равны 1 000 и 999, поэтому граница достижима

При фиксированных отметках требование увеличивает V без изменения C. Для цели q следующая акция возможна начиная с R=(q+1)cp/α−V, если ее допускает потолок количества N. Равенство дает следующую акцию. Для дискретных миллионных USD используется округление R вверх. Прибавка 422,88 USD меняет {claim["changed_rows"]} из 300 пакетов, из них A в {claim["changed_a"]} и B в {claim["changed_b"]}. Первый такой срез {first["month"]} дает цель A {first["target_a"]} вместо 1 000, а первый новый лот достигается при требовании ровно {usd(first["next_claim_a_exact_micro"])} USD. При N по A первое изменение на срезе {neutral["month"]} поднимает цель с 727 до {neutral["target_a"]}. Следующая акция после 727 достижима при требовании {usd(neutral["next_claim_a_min_micro"], 6)} USD, точный порог равен 80 800 000/3 миллионных USD. [Требования и целые заявки](claim_sensitivity.csv) [Касания и соседние значения](call_examples.csv)

Требование меняет на {extra_changes} пакетов больше, чем самый чувствительный из восьми ценовых сдвигов. Сдвиг цены A меняет одновременно NAV и стоимость одной акции, а требование меняет только NAV. Поэтому повышение отметки A сокращает ее целевое количество или сохраняет его, тогда как положительное требование увеличивает или сохраняет цель обеих бумаг. Для возможности подать и исполнить эти изменения отдельно проверяются доступная касса, резерв и последующая цена. До расчета тех стадий исполнение остается UNKNOWN

## Граница рыночного расчета

Все 300 срезов проверяют учебный целевой модуль. В отдельной архивной сводке штаба для 25-летнего горизонта у 284 из 113 429 ключей H60 отсутствует допустимое закрытие в конце следующего месяца. Пропуски затрагивают 169 месяцев. Эта неопределенность относится к оценке счета после решения. В R104 Sol 1 рыночный прогон имеет статус STOP, число пройденных рыночных лет равно нулю, результат непрерывного рыночного счета UNKNOWN. [Архивная сводка штаба](../../../README.md)
"""


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    try:
        result = analyze(read_signals(repo / SOURCE))
        info = summarize(repo, result)
        manuscript = chapter(result, info)
    except ValueError as error:
        status = "UNKNOWN" if str(error).startswith("UNKNOWN") else "STOP"
        (out / "summary.json").write_text(
            json.dumps(dict(revision=REVISION, status=status, reason=str(error)), ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        raise
    for name, fields in TABLES.items():
        csv_out(out / f"{name}.csv", result[name], fields)
    (out / "summary.json").write_text(
        json.dumps(info, default=json_number, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (out / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата>")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
