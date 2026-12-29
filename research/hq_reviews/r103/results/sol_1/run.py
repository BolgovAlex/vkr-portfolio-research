"""Публикация результатов учебного модуля и архивных проверок Sol 1"""

import csv
import gzip
import io
import json
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis_r103 import LENGTHS, analyze
from archive import REVISION, SIGNALS, load, month_index
from lesson import EXAMPLE_CODES, EXAMPLE_OLD, NAV, examples, staircase
from markowitz import target_at_risk


TABLES = {
    "months": ("signal", "return_month", "rows", "p", "h60", "h60_one_source", "h60_cut1996"),
    "windows": ("years", "required", "first_month", "last_month", "market_status"),
    "coverage_modes": ("years", "mode", "ready", "unknown"),
    "stability": ("years", "mode", "decisions", "windows", "sustained_16", "insufficient", "unknown"),
    "longest": ("years", "mode", "longest_months", "first_signal", "last_signal"),
    "persistence_witnesses": ("years", "mode", "place", "series", "spell"),
    "risk_staircase": ("risk_left", "risk_right", "left_included", "right_included", "quantity_a", "quantity_b"),
    "target_examples": ("case", "month", "nav_micro", "old_a", "old_b", "codes", "target_a", "target_b"),
}


def csv_out(path, rows, columns):
    if rows:
        columns = (*columns, *(field for field in rows[0] if field not in columns))
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def gzip_out(path, rows, columns):
    with path.open("wb") as file:
        with gzip.GzipFile(filename="", mode="wb", fileobj=file, mtime=0) as zipped:
            with io.TextIOWrapper(zipped, newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)


def compressible_pool(result):
    for row, base, one_source in zip(result["months"], result["sets"]["h60"], result["sets"]["h60_one_source"]):
        if base is not None:
            for series, spell in sorted(base):
                yield dict(signal=row["signal"], series=series, spell=spell, one_source=int((series, spell) in one_source))


def json_number(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def summary(archive, result):
    begin = month_index("1966-11")
    warmup = archive.dates[begin]
    archive_missing = [day for day, xnys, present in archive.calendar_diffs if xnys is True and present is False]
    return dict(
        revision=REVISION, input_sha256=archive.hashes, market="US", runtime="CPython 3.13",
        markowitz=dict(
            risk_fixed=10, commission_bp=3, issue_cap=Fraction(1, 10), neutral_hold_limit=Fraction(3, 40),
            risk_example=dict(
                nav_micro=NAV, old=EXAMPLE_OLD, codes=EXAMPLE_CODES, first_drop_infimum=Fraction(15, 2),
                drop_attained_at_infimum=False, first_integer_risk_with_drop=8,
                first_integer_risk_quantity=target_at_risk(NAV, EXAMPLE_OLD, EXAMPLE_CODES, 8)[1],
                risk_10_quantity=target_at_risk(NAV, EXAMPLE_OLD, EXAMPLE_CODES, 10)[1],
                risk_20_quantity=target_at_risk(NAV, EXAMPLE_OLD, EXAMPLE_CODES, 20)[1],
                staircase_rows=len(result["risk_staircase"]),
            ),
        ),
        archive=dict(
            calendar_months=len(archive.dates), month_lists_including_lookback_and_control=len(archive.features),
            decisions=len(result["months"]), dated_decisions=sum(row["rows"] is not None for row in result["months"]),
            pool_ready_dates=sum(row["h60"] is not None and row["h60"] >= 16 for row in result["months"]),
            unknown_full_history_dates=sum(row["h60"] is None for row in result["months"]),
            published_coverage_checks=len(result["months"]),
            h60_keys=sum(len(keys) for keys in result["sets"]["h60"] if keys is not None),
            calendar_sessions_without_archive=len(archive_missing),
            last_calendar_date_without_archive=archive_missing[-1].isoformat() if archive_missing else None,
            required_first_membership_month=warmup.signal.strftime("%Y-%m"),
            required_first_price_session=warmup.first253.isoformat() if warmup.first253 else None,
            cut1996_history_first_signal=next((row["signal"] for row in result["months"]
                                             if row["h60_cut1996"] is not None), None),
        ),
        windows=result["windows"], coverage_details=result["coverage_details"], stability=result["stability"],
        longest=result["longest"], prefix_checks=result["prefix_checks"],
        limits=dict(
            actual_security_identity="UNKNOWN", actual_version_availability="UNKNOWN",
            archive_market_result="UNKNOWN", new_market_run="STOP", market_years_run_in_r103=0,
            joined_training_account="HQ_ONLY",
        ),
    )


def chapter(result, info):
    horizon_table = [
        "| Цель, лет | Решения | Есть состав | H60 от 16 | H60 с одним источником | H60 при отсечении истории | H60 в полной маске |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in result["windows"]:
        horizon_table.append(
            f'| {row["years"]} | {row["required"]} | {row["dated_months"]} | {row["h60_ready"]}'
            f' | {row["h60_one_source_ready"]} | {row["h60_cut1996_ready"]} | {row["h60_full_mask_ready"]} |'
        )
    stable_table = [
        "| Цель, лет | Окна 12 / 60 / 120 с 16 общими ключами | То же при одном источнике | Максимум подряд | Максимум при одном источнике |",
        "| ---: | :---: | :---: | ---: | ---: |",
    ]
    longest = {(row["years"], row["mode"]): row for row in result["longest"]}
    for w in result["windows"]:
        years = w["years"]
        entries = [row for row in result["stability"] if row["years"] == years]
        hits = [" / ".join(str(row["sustained_16"]) for row in entries if row["mode"] == mode)
                for mode in ("h60", "h60_one_source")]
        stable_table.append(
            f'| {years} | {hits[0]} | {hits[1]} | {longest[years, "h60"]["longest_months"]}'
            f' | {longest[years, "h60_one_source"]["longest_months"]} |'
        )
    broad = longest[50, "h60"]
    stricter = longest[50, "h60_one_source"]
    masked_base_period = longest[50, "h60_full_mask"]
    masked_source_period = longest[50, "h60_one_source_full_mask"]
    last = result["windows"][-1]
    raw = info["archive"]
    nominal = info["coverage_details"][50]["h60"]
    masked = info["coverage_details"][50]["h60_full_mask"]
    first = result["risk_staircase"][0]
    second = result["risk_staircase"][1]
    lesson = info["markowitz"]["risk_example"]

    return f"""# Учебная цель Марковица и устойчивость совместного состава

## Аналитический кандидат и целые акции

В учебной задаче доли двух бумаг неотрицательны и ограничены 10% каждая, поэтому их сумма автоматически не выше 20% при допустимых 80%. У сценариев равные вероятности и независимые бумаги, так что дисперсия линейного дохода равна сумме двух вкладов vᵢxᵢ². При прежней доле u задача разделяется на две одномерные функции

$$
g(x)=\\mu x-\\frac{{\\lambda v}}{{2}}x^2-f|x-u|,\\qquad 0\\leq x\\leq 1/10
$$

Для U и D математические ожидания равны 0,03 и −0,03, дисперсия каждой равна 0,0001. На U производная даже на ветви покупки при λ≤20 и x≤0,1 не ниже 0,0295, поэтому решение на 10%. На D производная не выше −0,0297 даже на ветви продажи, поэтому решение в нуле. Эти оценки действуют и при исходной доле выше потолка

Для N ожидание нулевое, а дисперсия равна 0,0004. На ветви x<u производная равна f−λvx, на ветви x>u она равна −λvx−f. Строгая вогнутость и смена знака дают точное условие

$$
x_N=\\min\\!\\left(u,\\frac1{{10}},\\frac{{f}}{{\\lambda v}}\\right)
=\\min\\!\\left(u,\\frac1{{10}},\\frac3{{4\\lambda}}\\right)
$$

При λ=10 и комиссии 3 б.п. верхний край удержания равен 3/40. Прежнее количество сохраняется точно, если прежняя доля не выше этого края и потолка. Сверхлимитная доля сокращается до допустимого кандидата. Если кандидата приходится менять, число акций округляется вниз от NAV, умноженного на целевую долю и деленного на цену одной акции. Для A при NAV 400 USD и трех прежних акциях кандидат N сохраняет три. Уменьшение NAV на один миллионный USD дает две целевые акции. [Примеры вызова](target_examples.csv)

На учебном счете 100 000 USD, кодах UN и прежних 500 акциях нейтральной B количество B равно min(500,⌊3750/λ⌋), количество A постоянно и равно 1 000. Первый участок от {first["risk_left"]} до {first["risk_right"]} включительно дает 500 акций B. В точке {lesson["first_drop_infimum"]} количество сохраняется, а сразу справа становится {second["quantity_b"]}. Первый целый коэффициент с изменением равен 8 и дает {lesson["first_integer_risk_quantity"]} акций. При λ=10 целевое количество равно {lesson["risk_10_quantity"]}, при λ=20 равно {lesson["risk_20_quantity"]}. Комиссия создает область удержания положительной нейтральной доли. При нулевой комиссии и положительном λ ее точный кандидат равен нулю. [Точные включенные и исключенные границы](risk_staircase.csv)

## Календарь, покрытие и пригодные входы

Для архива текущий P требует 253 пар обычных и скорректированных закрытий и отсутствия отмеченного конфликта. Для H60 текущая серия и ее spell должны иметь прежний P во всех месяцах от t−61 до t−2. По каждому из этих ключей нужны скорректированная отметка и сохранение периода членства на конце следующего месяца, строго раньше текущего сигнала. Размер H60 сохраняет UNKNOWN при пропуске целого списка. Ужесточение «один источник» проверяет sources253=1 у текущего и исторических признаков и same_source_end=1 на каждом из 60 концов. Эти флаги не устанавливают единую шкалу или идентичность выпуска

{chr(10).join(horizon_table)}

Календарная проекция содержит {raw["calendar_months"]} месяцев. У состава есть {raw["month_lists_including_lookback_and_control"]} месячных снимка, включая предысторию и контрольное закрытие. В выданной сверке дат {raw["calendar_sessions_without_archive"]} календарных сессий без наблюдений архива, последняя {raw["last_calendar_date_without_archive"]}. Для старта управления в январе 1972 нужен состав с {raw["required_first_membership_month"]} и ценовой прогрев с {raw["required_first_price_session"]}. При отсечении состава до января 1996 H60 впервые определим на {raw["cut1996_history_first_signal"]}. Проекция до этой даты в отсеченном варианте сохраняет UNKNOWN

В максимальном окне подтверждены {last["h60_ready"]} последовательных сигналов с H60 от 16 начиная с {nominal["first"]}. Это {len(nominal["full_return_years"])} полных календарных лет пригодных входов по месяцу управления. Полностью в области маски с 1990 находятся {last["h60_full_mask_ready"]} сигнальных окон, с {masked["first"]}, что дает {len(masked["full_return_years"])} полных календарных лет входов. Рыночных лет, пройденных в R103, ноль. [Даты и пересечения](months.csv) [Пулы](pool.csv.gz) [Длительность входов](coverage_modes.csv)

## Сколько решений подряд допускают одни и те же 16 ключей

Для конца каждого окна считаем по каждому ключу длину непрерывного присутствия в H60 до этой даты. Пересечение последних L пулов состоит ровно из ключей с длиной не меньше L. Поэтому 16-е наибольшее значение длины дает максимальный отрезок, заканчивающийся этой датой, на котором сохраняются 16 одинаковых пар series и spell. Начало каждого горизонта отдельно ограничивает этот отрезок

{chr(10).join(stable_table)}

На 50-летней оси базовый максимум составляет {broad["longest_months"]} месяцев с {broad["first_signal"]} по {broad["last_signal"]}. На всем отрезке общими остаются {broad["common_keys"]} ключей. При одном источнике максимум составляет {stricter["longest_months"]} месяцев с {stricter["first_signal"]} по {stricter["last_signal"]}. Если сравнивать только внутри полной маски с 1990, те же максимумы равны {masked_base_period["longest_months"]} и {masked_source_period["longest_months"]} месяцам соответственно. Достигающие группы из 16 ключей сохранены отдельно. Они определены по всем датам окна ретроспективно. Отбор каждого пула выполнен отдельно без исходов текущего и последующего решений. Удаление будущих строк проверено на трех датах. [Число окон](stability.csv) [Границы](longest.csv) [Свидетели](persistence_witnesses.csv)

Архив остается поздней реконструкцией. Реальный состав широкого рынка, исходная доступность версий, фактическое исполнение и результаты рыночного счета UNKNOWN. Учебная цель проверяет интерфейс программы. Рыночное решение остается STOP
"""


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    try:
        # Учебная задача изолирована от архива и от ленты будущего исполнения
        risk_rows = staircase()
        target_rows = examples(repo / SIGNALS)
        archive = load(repo)
        result = analyze(archive)
        result["risk_staircase"] = risk_rows
        result["target_examples"] = target_rows
        info = summary(archive, result)
        manuscript = chapter(result, info)
    except (ValueError, ArithmeticError) as error:
        (out / "summary.json").write_text(
            json.dumps(dict(revision=REVISION, status="STOP", reason=str(error)), ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        raise
    for name, fields in TABLES.items():
        csv_out(out / f"{name}.csv", result[name], fields)
    gzip_out(out / "pool.csv.gz", compressible_pool(result), ("signal", "series", "spell", "one_source"))
    gzip_out(out / "stable_windows.csv.gz", result["stable_windows"],
             ("years", "mode", "decisions", "first_signal", "last_signal", "status", "common_series_same_spell"))
    (out / "summary.json").write_text(
        json.dumps(info, default=json_number, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (out / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата>")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
