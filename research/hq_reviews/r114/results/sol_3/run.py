"""Сверка публичных агрегатов R114 и очередь недостающих свидетельств."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal
from hashlib import file_digest
import json
from pathlib import Path
import sys

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import EVIDENCE_FIELDS, GAP_PRICES, evidence, whole_number

INPUT_REVISION = "99eb514a275b962153243f241e2fde3c9a30f5d4"
PREFIX = Path("research/hq_reviews/r114")
MANIFEST_HASH = "8a34ae63418d0b1f86936d350851d8320836843497884abdb6f3ae65d6b3bacb"
GROUP_HISTORY = {"all": 0, "p60": 60, "q60": 60, "p72": 72, "q72": 72}
GROUPS = tuple(GROUP_HISTORY)
MAIN_START, MAIN_END = "1997-01", "2021-12"
WINDOWS = (
    (MAIN_START, MAIN_END), (MAIN_START, "2021-11"), (MAIN_END, MAIN_END),
    ("1987-01", MAIN_END), ("1982-01", MAIN_END),
)
MONTHS = tuple(f"{year}-{month:02}" for year in range(1972, 2022) for month in range(1, 13))
DATING_FIELDS = ("month", "signal", "end", "sessions")
PRICE_FIELDS = ("positive", *GAP_PRICES)
OUTCOME_COUNTS = ("n", *PRICE_FIELDS, "end_ret", "strict_month", "quoted_month", "exit_positive")
OUTCOME_FIELDS = (*DATING_FIELDS, "group", *OUTCOME_COUNTS)
GAP_FIELDS = ("month", "signal", "end", *EVIDENCE_FIELDS, "positive_days", *GROUPS[1:], "n")
QUEUE_FIELDS = ("month", "signal", "end", "group", "price", "membership", "chain", "cash", "action")
METRICS = (
    "gaps", "strict_breaks", "quoted_breaks", "quote_complete", "ret_fragment", "no_ret_after_break",
    "numeric_end_ret_gaps", "numeric_ret_from_break", "first_ret_on_break", "first_ret_later",
    "fragment_with_numeric_end", "fragment_before_end_only",
    "strict_missing_sessions", "quoted_missing_sessions",
    "find_event", "verify_id", "check_mark", "unknown_cash",
    *(f"gap_{price}" for price in GAP_PRICES),
)
SCOPE = {
    "data": "US_DEVELOPMENT_AGGREGATES",
    "unit": "issue_and_signal_pair",
    "cash": "UNKNOWN",
    "market_run": "STOP",
    "market_years_completed": 0,
    "observation_boundary": "END_INCLUSIVE",
}


class InputMissing(ValueError):
    """Нет целой строки необходимой сетки или файла из описи."""


def require(condition, label, reason):
    if not condition:
        raise ValueError(f"{label} - {reason}")


def sha256(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def verify_inputs(repo):
    manifest = repo / PREFIX / "sol_3.sha256"
    require(sha256(manifest) == MANIFEST_HASH, "sol_3.sha256", "хеш описи изменился")
    declared = {name: digest for digest, name in (
        line.split() for line in manifest.read_text(encoding="utf-8").splitlines()
    )}
    inputs = {}
    for name in ("sol_3-paths.txt", "shared/gaps.csv", "shared/outcomes.csv"):
        relative = PREFIX / name
        digest = sha256(repo / relative)
        require(digest == declared[str(relative)], name, "хеш входа изменился")
        inputs[name] = digest
    return {"revision": INPUT_REVISION, "manifest_sha256": MANIFEST_HASH, "sha256": inputs}


def projected_rows(file, fields, label):
    reader = csv.reader(file)
    header = next(reader, None)
    if header is None:
        raise InputMissing(f"{label} - отсутствует заголовок")
    require(len(set(header)) == len(header) and set(fields).issubset(header),
            label, "нет необходимых полей или есть повтор столбца")
    indexes = {field: header.index(field) for field in fields}
    last = max(indexes.values())
    for row in reader:
        require(last < len(row), label, f"пропущены поля в строке {reader.line_num}")
        yield {field: row[index] for field, index in indexes.items()}


def load_outcomes(rows):
    outcomes, calendar = {}, {}
    for row in rows:
        month, group = row["month"], row["group"]
        require(month in MONTHS and group in GROUPS, "outcomes", "неизвестный месяц или группа")
        key = month, group
        require(key not in outcomes, key, "повтор строки исходов")
        signal, end = (date.fromisoformat(row[field]) for field in ("signal", "end"))
        sessions = whole_number(row["sessions"], "sessions")
        require(signal.isoformat() == row["signal"] and end.isoformat() == row["end"]
                and signal < end and end.isoformat().startswith(month) and sessions > 0,
                key, "противоречивые даты или число сессий")
        dates = {"month": month, "signal": row["signal"], "end": row["end"], "sessions": sessions}
        require(calendar.setdefault(month, dates) == dates, key, "разная календарная граница между группами")
        counts = {field: whole_number(row[field], field) for field in OUTCOME_COUNTS}
        n, positive = counts["n"], counts["positive"]
        require(sum(counts[price] for price in PRICE_FIELDS) == n, key, "не сходятся конечные цены")
        require(counts["exit_positive"] <= positive and counts["strict_month"] <= positive
                and counts["strict_month"] <= counts["quoted_month"] <= counts["end_ret"] <= n,
                key, "не сходятся счетчики цепочек и конечного RET")
        outcomes[key] = {"group": group, **dates, **counts}

    for index, month in enumerate(MONTHS):
        for group, history in GROUP_HISTORY.items():
            present = (month, group) in outcomes
            if index >= history and not present:
                raise InputMissing(f"outcomes - отсутствует строка {(month, group)}")
            require(not (index < history and present), (month, group), "группа до доступной предыстории")
        if index > 0:
            previous = MONTHS[index - 1]
            require(calendar[month]["signal"] == calendar[previous]["end"],
                    month, "непрерывность сигнала и конца нарушена")
    return outcomes, calendar


def gap_groups(row, outcomes):
    month = row["month"]
    flags = {group: row[group] for group in GROUPS[1:]}
    for group, value in flags.items():
        key = month, group
        expected = ("0", "1") if key in outcomes else ("",)
        require(value in expected, key, "флаг предыстории противоречит доступности группы")
    for subset, superset in (("p60", "q60"), ("p72", "q72"), ("p72", "p60"), ("q72", "q60")):
        require(flags[subset] != "1" or flags[superset] == "1",
                (month, subset, superset), "нарушено вложение групп")
    return ["all", *(group for group, value in flags.items() if value == "1")]


def gap_counts(row, state, n, strict_lag, quoted_lag):
    chain, terminal = state["chain"], row["last_ret"] == "numeric"
    complete, fragment = chain == "QUOTE_COMPLETE", chain == "RET_FRAGMENT"
    observed = complete or fragment
    first_on_break = observed and int(row["ret_offset"]) == 0
    return {
        "gaps": n, "strict_breaks": n, "quoted_breaks": n * (not complete),
        "quote_complete": n * complete, "ret_fragment": n * fragment,
        "no_ret_after_break": n * (not observed), "numeric_end_ret_gaps": n * terminal,
        "numeric_ret_from_break": n * observed, "first_ret_on_break": n * first_on_break,
        "first_ret_later": n * (observed and not first_on_break),
        "fragment_with_numeric_end": n * (fragment and terminal),
        "fragment_before_end_only": n * (fragment and not terminal),
        "strict_missing_sessions": n * strict_lag, "quoted_missing_sessions": n * quoted_lag,
        state["action"].lower(): n, "unknown_cash": n,
        f"gap_{row['price']}": n,
    }


def collect_gaps(rows, outcomes, calendar):
    by_month, queue = defaultdict(Counter), defaultdict(Counter)
    examples = []
    for row in rows:
        month = row["month"]
        if month not in calendar:
            raise ValueError("gaps - неизвестный месяц")
        try:
            state = evidence(row)
            sessions, strict_lag, quoted_lag, positive_days, n = (
                whole_number(row[name], name) for name in ("sessions", "p_lag", "q_lag", "positive_days", "n")
            )
            dates = calendar[month]
            require(row["signal"] == dates["signal"] and row["end"] == dates["end"] and sessions == dates["sessions"],
                    month, "граница gaps расходится с outcomes")
            require(sessions - strict_lag <= positive_days < sessions and n > 0,
                    month, "противоречивое число отметок или пар")
            groups = gap_groups(row, outcomes)
        except ValueError as error:
            raise ValueError(f"gaps {month} - {error}") from error
        totals = gap_counts(row, state, n, strict_lag, quoted_lag)
        for group in groups:
            by_month[month, group].update(totals)
            if MAIN_START <= month <= MAIN_END:
                identity = {**dates, "group": group, "price": row["price"], "membership": row["membership"], **state}
                key = tuple(identity[name] for name in QUEUE_FIELDS)
                queue[key].update(totals)
        if (MAIN_START <= month <= MAIN_END and row["price"] == "quote"
                and state["chain"] == "RET_FRAGMENT" and row["last_ret"] == "numeric"):
            examples.append({
                **dates, "price": row["price"], "membership": row["membership"], "last_ret": row["last_ret"],
                "strict_lag": strict_lag, "quoted_lag": quoted_lag, "ret_offset": row["ret_offset"],
                "groups": groups, "n": n, **state,
            })
    return by_month, queue, examples


def check_totals(outcome, counts):
    key = outcome["month"], outcome["group"]
    for price in GAP_PRICES:
        require(counts[f"gap_{price}"] == outcome[price], key, f"не сходится конечный статус {price}")
    gaps, quoted = counts["gaps"], counts["quote_complete"]
    require(gaps == outcome["n"] - outcome["positive"] == counts["strict_breaks"],
            key, "не сходится размер разрывов")
    require(gaps == quoted + counts["ret_fragment"] + counts["no_ret_after_break"]
            and gaps - quoted == counts["quoted_breaks"],
            key, "не сходится классификация разрывов")
    numeric_gaps = counts["numeric_end_ret_gaps"]
    quote_positive = outcome["quoted_month"] - quoted
    numeric_positive = outcome["end_ret"] - numeric_gaps
    require(quoted <= numeric_gaps and outcome["strict_month"] <= quote_positive <= numeric_positive <= outcome["positive"],
            key, "не сходится наблюдаемость RET при положительной или пропавшей цене")
    require(counts["numeric_ret_from_break"] == quoted + counts["ret_fragment"]
            == counts["first_ret_on_break"] + counts["first_ret_later"],
            key, "не сходятся численные RET от разрыва до end")
    require(gaps == counts["unknown_cash"] == sum(counts[field] for field in ("find_event", "verify_id", "check_mark")),
            key, "не сходится очередь свидетельств")


def monthly_rows(outcomes, by_month):
    for (month, group), outcome in sorted(outcomes.items(), key=lambda item: (item[0][0], GROUPS.index(item[0][1]))):
        counts = by_month[month, group]
        check_totals(outcome, counts)
        yield {**outcome, **{name: counts[name] for name in METRICS}}


def queue_rows(queue):
    metrics = (
        "gaps", "numeric_end_ret_gaps", "numeric_ret_from_break", "first_ret_on_break", "first_ret_later",
        "strict_missing_sessions", "quoted_missing_sessions",
    )
    for key, counts in sorted(queue.items()):
        yield {**dict(zip(QUEUE_FIELDS, key, strict=True)), **{name: counts[name] for name in metrics}}


def periods(monthly):
    for start, end in WINDOWS:
        for group in GROUPS:
            rows = [row for row in monthly if row["group"] == group and start <= row["month"] <= end]
            yield {
                "start_month": start, "end_month": end, "group": group, "months": len(rows),
                **{field: sum(row[field] for row in rows) for field in (*OUTCOME_COUNTS, *METRICS)},
            }


def requirements():
    starts = {
        "FIND_EVENT": (
            "Сопоставить прежний выпуск и возможного правопреемника с записью обязательного события эмитента или депозитария",
            "Последнее подтвержденное наблюдение и даты действия записи до end",
        ),
        "VERIFY_ID": (
            "Подтвердить идентификатор выпуска и действующие коды акции и площадки в датированном справочнике",
            "Идентификаторы на signal и end, точный срок действия каждого кода",
        ),
        "CHECK_MARK": (
            "Сверить источник конечной отметки, ее статус, валюту, единицы и связь с выпуском",
            "Отметка на end и последняя подтвержденная отметка до end",
        ),
    }
    criteria = (
        (
            "EXCHANGE",
            "Идентификатор события, старый и новый выпуск, вид действия, коэффициент обмена, условия дробей и денежной компенсации",
            "Дата вступления в силу и дата фактической поставки, если поставка состоялась",
            "Условия эмитента или депозитария и запись поставки на конкретном счете при наличии",
        ),
        (
            "ENTITLEMENT",
            "Идентификатор события и счета, допустимое количество на установленную дату, ставка, валюта, условия расчета и дробей",
            "Дата возникновения права, даты ex и record по условиям события, срок расчета позиции при его применимости",
            "Связь условий события с датированным остатком и допустимым количеством на счете",
        ),
        (
            "PAYMENT",
            "Идентификатор события или требования и счета, проводка, валюта, суммы до и после удержаний, статус расчета",
            "Плановая дата для сверки и дата фактической проводки или расчета",
            "Подтверждение фактического денежного зачисления по связанному требованию",
        ),
        (
            "AVAILABILITY",
            "Связь с проводкой и счетом, доступный остаток в нужной валюте, ограничения и статус их снятия",
            "Время снятия ограничений и проверки остатка относительно момента принятия следующего решения",
            "Доказательство возможности расходовать подтвержденную сумму на проверяемый момент",
        ),
    )
    for action, (check, check_dates) in starts.items():
        for stage, fields, dates, source in criteria:
            yield {
                "action": action, "first_check": check, "first_check_dates": check_dates, "stage": stage,
                "required_fields": fields, "required_dates": dates, "required_evidence": source,
            }


def summarize(period_rows, queue, examples, monthly_count, inputs):
    primary = {
        row["group"]: row for row in period_rows
        if row["start_month"] == MAIN_START and row["end_month"] == MAIN_END
    }
    by_price = {
        group: {price: Counter() for price in GAP_PRICES} for group in GROUPS
    }
    totals = defaultdict(Counter)
    for row in queue:
        group, price = row["group"], row["price"]
        counts = by_price[group][price]
        counts["gaps"] += row["gaps"]
        counts[row["chain"]] += row["gaps"]
        totals[group][row["action"].lower()] += row["gaps"]
        totals[group]["gaps"] += row["gaps"]
    for group, row in primary.items():
        for field in ("gaps", "find_event", "verify_id", "check_mark"):
            require(totals[group][field] == row[field], group, "не сходится итог очереди 1997-2021")
    statuses = ("gaps", "QUOTE_COMPLETE", "RET_FRAGMENT", "NO_RET_AFTER_BREAK")
    return {
        "status": "OK", "scope": SCOPE, "runtime": "CPython 3.13", "inputs": inputs,
        "monthly_group_rows": monthly_count, "queue_rows": len(queue),
        "primary_window": primary,
        "primary_price_detail": {
            group: {
                price: {field: counts[field] for field in statuses} for price, counts in by_price[group].items()
            }
            for group in GROUPS
        },
        "periods": period_rows,
        "examples": sorted(examples, key=lambda row: (row["month"], row["strict_lag"], row["quoted_lag"])),
    }


def count_label(number):
    return f"{number:,}".replace(",", " ")


def percent(numerator, denominator):
    return f"{Decimal(numerator) * 100 / denominator:.3f}".replace(".", ",")


def main_row(label, row):
    metrics = (
        "n", "gaps", "numeric_end_ret_gaps", "numeric_ret_from_break",
        "quote_complete", "ret_fragment", "no_ret_after_break", "quoted_breaks",
    )
    return f"| {label} | " + " | ".join(count_label(row[field]) for field in metrics) + " |"


def build_section(summary):
    primary = summary["primary_window"]
    all_rows, p60 = (primary[group] for group in ("all", "p60"))
    first_299 = {
        row["group"]: row for row in summary["periods"]
        if row["start_month"] == MAIN_START and row["end_month"] == "2021-11"
    }
    december = {
        row["group"]: row for row in summary["periods"]
        if row["start_month"] == MAIN_END and row["end_month"] == MAIN_END
    }
    extra = {}
    for year in ("1987-01", "1982-01"):
        extra[year] = {
            row["group"]: row for row in summary["periods"] if row["start_month"] == year
        }
    example = summary["examples"][0]
    by_price = summary["primary_price_detail"]["all"]
    complete_label = count_label(all_rows["quote_complete"])
    gap_drop = count_label(all_rows["gaps"] - p60["gaps"])

    return f"""## Какой RET остается при разрыве и какие сведения нужны для учета

Единица расчета - пара выпуска и сигнала. Из {count_label(all_rows["n"])} пар на 300 сигналах 1997-2021 у {count_label(all_rows["gaps"])} нет положительной цены на следующем закрытии XNYS. В первые 299 месяцев зафиксировано {count_label(first_299["all"]["gaps"])} таких пар из {count_label(first_299["all"]["n"])}, в декабре еще {december["all"]["gaps"]} из {count_label(december["all"]["n"])}. Для p60 это {count_label(first_299["p60"]["gaps"])} из {count_label(first_299["p60"]["n"])} и отдельно {december["p60"]["gaps"]} из {count_label(december["p60"]["n"])} в декабре. У всех декабрьских разрывов отсутствует конечная строка и численный RET от дня разрыва до конца месяца [Сверка по месяцам](monthly.csv)

| Группа | Все пары | Без положительной цены | Численный RET на end | Численный RET от дня разрыва | Полная цепочка с оценкой | Фрагмент RET | RET от обрыва отсутствует | Разрыв расширенной цепочки |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{main_row("Все кандидаты", all_rows)}
{main_row("Строгая предыстория p60", p60)}

Строгая цепочка прерывается у каждой пары без положительной конечной цены. Расширенный критерий подтверждает цепочку у {complete_label} пар с котировочной оценкой. Еще у {all_rows["ret_fragment"]} пар остается численный RET при разрыве расширенной цепочки. Только у одной из них численный RET есть на end. В {all_rows["fragment_before_end_only"]} случаях численный RET наблюдался только до end, включая {by_price["absent"]["RET_FRAGMENT"]} пар без конечной строки и {by_price["blank"]["RET_FRAGMENT"]} с пустым полем цены. Срок и база изменения по разорванной цепочке остаются UNKNOWN. В августе 2003 при численном конечном RET и котировочной оценке отставание составило {example["strict_lag"]} сессий по строгому и {example["quoted_lag"]} по расширенному критерию. Для этой группы нужен CHECK_MARK [Классы и месяцы очереди](queue.csv)

Требование p60 использует только предысторию на сигнале и уменьшает число пар с разрывом на {gap_drop}. Их доля среди кандидатов меняется с {percent(all_rows["gaps"], all_rows["n"])}% до {percent(p60["gaps"], p60["n"])}%. Среди оставшихся разрывов у {p60["quote_complete"]} есть полная цепочка с оценкой, у {p60["ret_fragment"]} только фрагмент. За 35 лет расширенный критерий оставляет {count_label(extra["1987-01"]["all"]["quoted_breaks"])} обрывов у всех кандидатов и {count_label(extra["1987-01"]["p60"]["quoted_breaks"])} у p60. За 40 лет соответствующие числа {count_label(extra["1982-01"]["all"]["quoted_breaks"])} и {count_label(extra["1982-01"]["p60"]["quoted_breaks"])} [Сравнение окон и групп](periods.csv)

В основном окне для всех кандидатов очередь включает {count_label(all_rows["find_event"])} пар FIND_EVENT по отсутствующей строке или выходу по кодам и {count_label(all_rows["check_mark"])} пар CHECK_MARK по сохранившемуся допуску. По p60 это {count_label(p60["find_event"])} и {count_label(p60["check_mark"])}. VERIFY_ID предназначен для неизвестного кода, таких строк в опубликованных агрегатах ноль. Код на конечную дату служит только маршрутом проверки, причина ухода из списка UNKNOWN [Очередь по конечным статусам](queue.csv)

Для обмена нужны датированные условия эмитента или депозитария и связь выпусков. Для денежного права нужны условия события и допустимое количество на соответствующую дату. Для выплаты нужны связанная проводка и фактическая дата расчета. Расходуемость проверяется по доступному остатку и ограничениям на конкретный момент принятия решения. Котировочная оценка и полнота условного RET характеризуют покрытие ценовых данных. У всех {count_label(all_rows["unknown_cash"])} пар касса UNKNOWN, включая случаи с полной расширенной цепочкой ({complete_label} пары). Фактические позиции в агрегатах отсутствуют [Поля и даты для следующей проверки](requirements.csv)
"""


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    try:
        inputs = verify_inputs(args.repo)
        shared = args.repo / PREFIX / "shared"
        with (shared / "outcomes.csv").open(newline="", encoding="utf-8") as file:
            outcomes, calendar = load_outcomes(projected_rows(file, OUTCOME_FIELDS, "outcomes.csv"))
        with (shared / "gaps.csv").open(newline="", encoding="utf-8") as file:
            counts, queue, examples = collect_gaps(projected_rows(file, GAP_FIELDS, "gaps.csv"), outcomes, calendar)
        monthly = list(monthly_rows(outcomes, counts))
        pending = list(queue_rows(queue))
        period_rows = list(periods(monthly))
        summary = summarize(period_rows, pending, examples, len(monthly), inputs)
        section = build_section(summary)
    except (OSError, ValueError, csv.Error) as error:
        status = "UNKNOWN" if isinstance(error, (FileNotFoundError, InputMissing)) else "STOP"
        if isinstance(error, OSError):
            reason = "вход недоступен" if status == "UNKNOWN" else "ошибка чтения входа"
        else:
            reason = str(error)
        write_json(args.output / "summary.json", {
            "status": status, "reason": reason, "scope": SCOPE, "input_revision": INPUT_REVISION,
        })
        (args.output / "section.md").write_text(f"{status} - {reason}\n", encoding="utf-8")
        print(f"{status} - {reason}", file=sys.stderr)
        return 2
    for name, rows in (("monthly", monthly), ("queue", pending), ("periods", period_rows),
                       ("requirements", list(requirements()))):
        write_csv(args.output / f"{name}.csv", rows)
    (args.output / "section.md").write_text(section, encoding="utf-8")
    write_json(args.output / "summary.json", summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
