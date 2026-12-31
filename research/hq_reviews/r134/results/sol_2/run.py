"""Авторский выпуск разложения и парных интервалов R134"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r134 import feed
from r134.results.sol_2.api import BP, MONTHLY_THRESHOLD
from r134.results.sol_2.metrics import BLOCKS, COUNTS, decompositions, intervals, priority, windows, year_overview, yearly
from r134.results.sol_2.stream import read


BASE = "04689b93fe01160e8ccb3f9e99b1a50361aa6ea3"
R133_ACCEPTANCE = "10709994328bb6690e2d10bb97cfa8f7e9104963"
TASK = Path("research/hq_reviews/r134")
YEAR_FIELDS = ("period", "pair", "year", "months", "first_end", "last_end", "remaining_months")


def comparison(repo, rows):
    try:
        with (repo / TASK / "baseline.csv").open(newline="", encoding="utf-8") as stream:
            anchors = {
                (int(row["months"]), row["left"] + "/" + row["right"]): row
                for row in csv.DictReader(stream) if row["case"] == "FEE_3_S0"
            }
        matched = observed = 0
        for row in rows:
            if row["period"] == "LATE" or row["group"] != "ALL" or row["status"] not in ("STRICT", "FLAT"):
                continue
            observed += 1
            r = anchors[row["months"], row["pair"]]
            matched += (
                row["last_end"] == r["end"]
                and abs(row["left_end_usd"] - float(r["left_usd"])) <= 0.005001
                and abs(row["right_end_usd"] - float(r["right_usd"])) <= 0.005001
                and abs(row["relative_annual_bp"] - float(r["relative_annual_bp"])) <= 0.0000501
            )
    except OSError:
        return dict(status="UNKNOWN", reason="BASELINE_MISSING", matched=0, expected=6)
    except (ValueError, KeyError, TypeError):
        return dict(status="STOP", reason="BASELINE_STRUCTURE", matched=0, expected=6)
    status = "STOP" if matched != observed else "OK" if matched == 6 else "UNKNOWN"
    return dict(status=status, reason=None if status == "OK" else "BASELINE_COMPARISON", matched=matched, expected=6)


def write_csv(name, rows, fields=None):
    if fields is None:
        fields = tuple(rows[0])
    with name.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()} for row in rows)


def fmt(value, digits=2):
    if value is None:
        return "UNKNOWN"
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def pair_sum(a, b):
    return None if a is None or b is None else a + b


def label(component):
    return {"SELECTION": "выбор бумаг", "EQUITY_SHARE": "доля акций"}.get(component, "UNKNOWN")


def comparison_text(value):
    return {
        "CANDIDATE": "преимущество первой книги", "CONTROL": "преимущество второй книги",
        "PRACTICALLY_EQUAL": "практически равно", "INCONCLUSIVE": "неопределенно",
    }.get(value, "UNKNOWN")


def field(result, period, pair, group="ALL"):
    return next(row for row in result["effects"] if (row["period"], row["pair"], row["group"]) == (period, pair, group))


def section(result):
    h = result["scope"]
    main = field(result, "STRICT", "B/H")
    scope = result["priority"]
    atlas = [
        "| Пара | Комиссия | Доля при q-r | Выбор при q-r | Выбор при r-q | Доля при r-q | Средняя доля | Средний выбор | Всего |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for pair in ("B/H", "H/M", "H/E"):
        row = field(result, "STRICT", pair)
        composite = ("fee", "q_first", "r_second", "r_first", "q_second", "equity_share", "selection", "total")
        atlas.append(f"| {pair} | " + " | ".join(fmt(row[key + "_bps"]) for key in composite) + " |")
    table = [
        "| Горизонт | Пара | Месяцы | Среднее, б.п. | Нижняя 95% | Верхняя 95% | Правило роста |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in result["intervals"]:
        if row["block_months"] == BLOCKS[0]:
            table.append(f'| {row["period"]} | {row["pair"]} | {row["observed_months"]} | {fmt(row["mean_bps"], 3)} | '
                         f'{fmt(row["lower_bps"], 3)} | {fmt(row["upper_bps"], 3)} | {comparison_text(row["growth_rule"])} |')
    years = []
    for row in result["years_overview"]:
        if row["period"] != "STRICT" or row["smallest_year"] is None:
            continue
        bad, good = row["smallest_year"], row["largest_year"]
        swings = ", ".join(str(year) for year in row["reversal_years"]) or "нет"
        years.append(f'- {row["pair"]} - от {fmt(bad["year_total_bps"])} б.п. за {bad["year"]} год '
                     f'до {fmt(good["year_total_bps"])} б.п. за {good["year"]} год. '
                     f'Смена знака при исключении года - {swings}')
    priority_note = (
        f'По среднему двух порядков и отдельно в каждом порядке больше по модулю {label(scope["average"])}'
        if scope["stable"] else
        (f'Средний вклад больше по модулю у компонента «{label(scope["average"])}». '
         f'При порядке доля - корзина сильнее {label(scope["q_then_r"])}, '
         f'при порядке корзина - доля сильнее {label(scope["r_then_q"])}. '
         'Диагноз зависит от порядка')
        if scope["stable"] is False else "Приоритет остается UNKNOWN"
    )
    if scope["average"] == "SELECTION":
        next_step = (
            "По правилу плана первым проверяется ранжирование выпусков. Простой контроль сохраняет исторический "
            "прогноз и сравнивает способ распределения вложений при одинаковой общей доле акций"
        )
    elif scope["average"] == "EQUITY_SHARE":
        next_step = (
            "По правилу плана первым проверяется калибровка масштаба риска при историческом центре. "
            "Простой контроль масштабирует экспозицию по текущей волатильности"
        )
    else:
        next_step = "Основание для выбора следующего опыта остается UNKNOWN"
    late, full, cash = field(result, "LATE", "B/H"), field(result, "FLAT", "B/H"), field(result, "STRICT", "B/H", "CASH")
    hm = field(result, "STRICT", "H/M")
    late_hm = field(result, "LATE", "H/M")
    late_changes = next(row["reversal_years"] for row in result["years_overview"]
                        if (row["period"], row["pair"]) == ("LATE", "B/H"))
    late_no_years = ", ".join(str(year) for year in late_changes)
    year_note = (
        f'Знак B/H на позднем участке меняется при исключении {late_no_years} года. '
        if late_no_years else ""
    )
    hm_bounds = [row for row in result["intervals"] if row["pair"] == "H/M"]
    strict_rules = {row["growth_rule"] for row in hm_bounds if row["period"] == "STRICT"}
    flat_bounds = [row for row in hm_bounds if row["period"] == "FLAT"]
    threshold = MONTHLY_THRESHOLD * BP
    straddles_threshold = all(row["lower_bps"] is not None and row["upper_bps"] is not None
                              and row["lower_bps"] < 0 and row["upper_bps"] > threshold for row in flat_bounds)
    interval_note = (
        "Для H/M все три интервала строгого участка укладываются в полосу практического равенства. "
        "На условном полном горизонте их верхние границы выше порога, нижние ниже нуля"
        if strict_rules == {"PRACTICALLY_EQUAL"} and straddles_threshold else ""
    )
    stock_only = pair_sum(main["equity_share_bps"], main["selection_bps"])
    rule_count = sum(row["growth_rule"] == "INCONCLUSIVE" for row in result["intervals"])
    residuals = [main[key] for key in ("residual_qr_bps", "residual_rq_bps", "residual_mean_bps")]
    maximum = format(max(map(abs, residuals)), ".2e").replace(".", ",") if all(x is not None for x in residuals) else "UNKNOWN"
    issue = result.get("issue")
    issue_note = (
        f'Статус потока {issue["status"]}, причина {issue["reason"]}' + chr(10) * 2 if issue else ""
    )
    return f"""# Что изменило рост сохраненных книг

{issue_note}Срез США на месячных закрытиях с комиссией 3 б.п. на сторону. Оценка B/H относится к замене прогноза H на B, H/M - к переходу от Марковица к H, H/E служит простым контролем. В области расчета {h["signals"]} сигналов, из них {h["ready"]} с допуском к акциям. Строгий участок по 28.06.2019 включает {h["strict_signals"]} сигналов, из них {h["strict_ready"]} с допуском. Счетчик evaluated равен {h["evaluated"]} и включает общие строгие месяцы, где проверены все четыре капитала, обе подстановки факторов и полная сверка. Денежные месяцы входят в знаменатель

## Точный расчет на строгом участке

Лог-рост месяца равен ln(1 - fee) + L(q,r), где L(q,r) = ln(1 + qr). Доля q измеряется от капитала после комиссии, r - изменение корзины, веса которой нормированы внутри акционной части. Сначала заменялись q и r, затем r и q. Среднее по двум порядкам дает вклады доли и выбора, комиссия учитывается один раз. При нулевой экспозиции одной книги доходность второй используется как общий ориентир. При двух нулях остается только комиссия. На строгом участке B/H таких случаев с одной нулевой долей {main["left_zero_only"] + main["right_zero_only"]}, с обеими нулевыми {main["both_zero"]}. Показатели ниже суммированы в логарифмических б.п. за период

{chr(10).join(atlas)}

B завершил строгий участок с {fmt(main["left_end_usd"])} USD, H с {fmt(main["right_end_usd"])} USD. При уравнивании только комиссионного слагаемого разрыв B/H составляет {fmt(stock_only)} б.п. после исключения измеренной разницы комиссии {fmt(main["fee_bps"])} б.п. У H/M на строгом участке вклад доли акций {fmt(hm["equity_share_bps"])} б.п., вклад выбора {fmt(hm["selection_bps"])} б.п. Максимальная абсолютная невязка суммы трех вкладов для B/H за строгий горизонт - {maximum} б.п. лог-роста

{priority_note}. {next_step}. Вклад выбора совместно отражает состав и внутренние веса. Для проверки механизма доля акций и правила затрат фиксируются, сначала на одинаковом предшествующем состоянии, затем на собственном счете

## Поздние месяцы и годы

B/H за поздние 30 месяцев - {fmt(late["total_bps"])} б.п., за весь условный путь - {fmt(full["total_bps"])} б.п. Поздний прирост измерен от разных капиталов, накопленных к строгой границе. Вклад выбора H/M на позднем участке {fmt(late_hm["selection_bps"])} б.п. при вкладе доли {fmt(late_hm["equity_share_bps"])} б.п. Комиссионный вклад B/H в {cash["months"]} строгих денежных месяцах - {fmt(cash["fee_bps"])} б.п. Акционный вклад этих месяцев равен {fmt(pair_sum(cash["equity_share_bps"], cash["selection_bps"]))} б.п. Общие суммы и раздельные вклады допущенных и денежных месяцев даны в decomposition.csv

При исключении года вычитается его вклад по датам закрытия. Оба счета сохраняют прежнюю историю. {year_note}На строгом участке получены следующие крайние годовые вклады

{chr(10).join(years) or "- UNKNOWN"}

## Парные интервалы

Средние и границы приведены в логарифмических б.п. за месяц. Порог ln(1,005)/12 равен {fmt(MONTHLY_THRESHOLD * BP, 4)} б.п. В основной таблице 95%-е интервалы для круговых блоков 6 месяцев, 10 000 общих парных выборок. В intervals.csv также блоки 3 и 12 месяцев. Неопределенный по правилу роста результат получен в {rule_count} из {len(result["intervals"])} сочетаний пары, горизонта и длины блока

{chr(10).join(table)}

{interval_note}

Статистическое правило относится к разработке. FLAT подставляет ноль вместо неизвестного изменения у положительной позиции. Исторический исход и доступность версий остаются UNKNOWN. Рыночное исполнение имеет статус STOP
"""


def main(repo, output, root):
    months, scope, issue = read(root)
    periods = windows(months, feed.STRICT_END)
    effects = list(decompositions(periods))
    years = list(yearly(periods))
    cis = list(intervals(periods))
    control = comparison(repo, effects)
    integrity = next((row for row in effects if row["status"] == "STOP"), None)
    if issue is None and integrity is not None:
        issue = dict(status="STOP", reason=integrity["reason"], period=integrity["period"], pair=integrity["pair"])
    status = issue["status"] if issue else "OK_CONDITIONAL"
    if control["status"] == "STOP":
        status = "STOP"
    elif issue is None and (scope["signals"] != COUNTS["FLAT"] or control["status"] == "UNKNOWN"):
        status = "UNKNOWN"
    report = dict(
        base=BASE, archive=R133_ACCEPTANCE, status=status, issue=issue, scope=scope, comparison=control,
        input_manifest_sha256=sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest(),
        effects=effects, intervals=cis, priority=priority(effects), years_overview=year_overview(years),
        historical_availability="UNKNOWN", execution="STOP",
    )
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / "decomposition.csv", effects)
    write_csv(output / "intervals.csv", cis)
    write_csv(output / "years.csv", years, tuple(years[0]) if years else YEAR_FIELDS)
    (output / "summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True,
                                                     allow_nan=False) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(report), encoding="utf-8")
    print(status, f'{scope["signals"]}/{COUNTS["FLAT"]}')
    return report


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUTPUT R134_DATA")
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
