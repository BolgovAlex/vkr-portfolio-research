"""Сводка условных действий по известным ценам без записи отдельных строк"""

from collections import Counter
import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from api import feed, measure

CELLS = ("both", "only_K", "only_J", "neither")
COHORTS = ("UNKNOWN", "FULL", "PARTIAL")
PRIMARY = str(feed.PRIMARY)
LABELS = dict(free="Касса", due="Ближайший срок", past="Прежние старты",
              current="Новый старт", issuer="Лимит выпуска", stocks="Лимит акций")


def pair_cell(k, j):
    return ("neither", "only_J", "only_K", "both")[2 * k + j]


def action_kind(signed):
    live = [order for order in signed if order is not None and order != 0]
    has_buy, has_sell = any(x > 0 for x in live), any(x < 0 for x in live)
    return ("EMPTY", "SELL", "BUY", "MIXED")[2 * has_buy + has_sell]


def issuer_at_common_ends(row, n, d):
    """Минимум по выпуску при двух синхронных оценках, с худшим исполнением"""
    signed = feed.signed(row, n)
    known = [(qty * price, price if order < 0 else feed.ZERO)
             for qty, price, order in zip(n, row["z"], signed, strict=True) if order is not None]
    fee = feed.F * (row["e"] + sum((
        abs(order) * price for price, order in zip(row["z"], signed, strict=True) if order is not None
    ), feed.ZERO))
    minima = []
    for level in (1 - d, 1 + d):
        equity = 1 - row["C"] + level * row["C"] - fee
        minima.extend((equity + feed.F * missed) / 10 - value - missed for value, missed in known)
        minima.extend(equity / 10 - level * c for c in row["frozen"] if c > 0)
        if not known and row["C"] == 0:
            minima.append(equity / 10)
    return min(minima)


def check_r150(row, n):
    for short in (True, False):
        scores = feed.scores(row, n, feed.ZERO, short=short)
        scores["remaining"] = min(scores.pop("past"), scores.pop("current"))
        feed.require(scores == feed.old.scores(row, n, short=short), "Контроль R150")


def observe(row):
    """Сохранить в памяти признаки, пригодные для агрегации"""
    statuses = tuple(row["plans"][arm]["status"] for arm in feed.ARMS)
    feed.require(all(s in COHORTS for s in statuses), "Статусы R150")
    cohort = statuses[0] if statuses[0] == statuses[1] else "MIXED"
    records = {str(d): {} for d in feed.RADII}
    for arm in feed.ARMS:
        n = row["plans"][arm]["n"]
        kind = action_kind(feed.signed(row, n))
        if row["C"] == 0:
            check_r150(row, n)
        for d in feed.RADII:
            m = measure(row, arm, d, n)
            endpoint_pass = issuer_at_common_ends(row, n, d) >= 0
            exact_issuer_pass = "issuer" not in m["failures"]
            feed.require(
                (not m["ok"] or m["full"])
                and (m["active"] == (kind != "EMPTY"))
                and (not exact_issuer_pass or endpoint_pass)
                and (d > 0 or endpoint_pass == exact_issuer_pass),
                "Согласование допуска",
            )
            records[str(d)][arm] = dict(
                **m, kind=kind,
                missed_issuer=endpoint_pass and not exact_issuer_pass,
                false_admission=endpoint_pass and m["failures"] == ("issuer",),
            )
    return dict(day=row["day"], book=row["book"], cohort=cohort, statuses=statuses,
                checked_r150=row["C"] == 0, records=records)


def transition(rows, mode, useful_only):
    cells = Counter()
    months = set()
    for row in rows:
        k, j = (row["arms"][arm][mode] and (row["arms"][arm]["active"] or not useful_only) for arm in feed.ARMS)
        cells[pair_cell(k, j)] += 1
        if k or j:
            months.add(row["day"])
    return dict(cells={cell: cells[cell] for cell in CELLS}, months_with_any=len(months))


def by_arm(rows, arm):
    arm_rows = [r["arms"][arm] for r in rows]
    admitted = [r for r in arm_rows if r["ok"]]
    types = Counter(r["kind"] for r in admitted)
    patterns = Counter(r["failures"] for r in arm_rows if not r["ok"])
    useful = sum(r["active"] for r in admitted)
    return dict(
        useful=useful,
        useful_months=len({r["day"] for r in rows if r["arms"][arm]["ok"] and r["arms"][arm]["active"]}),
        useful_pct=round(100 * useful / len(rows), 2) if rows else None,
        admitted_empty=types["EMPTY"],
        admitted_types={kind: types[kind] for kind in ("BUY", "SELL", "MIXED")},
        blocked=len(arm_rows) - len(admitted),
        full_useful=sum(r["full"] and r["active"] for r in arm_rows),
        full_empty=sum(r["full"] and not r["active"] for r in arm_rows),
        full_only_useful=sum(r["full"] and not r["ok"] and r["active"] for r in arm_rows),
        failed_checks={key: sum(key in r["failures"] for r in arm_rows) for key in feed.CHECKS},
        failure_patterns=[dict(checks=keys, states=n) for keys, n in sorted(patterns.items())],
        issuer_missed_by_common_ends=sum(r["missed_issuer"] for r in arm_rows),
        false_admissions_by_common_ends=sum(r["false_admission"] for r in arm_rows),
        false_active_admissions_by_common_ends=sum(r["false_admission"] and r["active"] for r in arm_rows),
    )


def table(rows, d):
    based = [dict(day=r["day"], arms=r["records"][str(d)]) for r in rows]
    return dict(
        states=len(rows), months=len({r["day"] for r in rows}),
        status="OK" if rows else "UNKNOWN",
        useful_pairs=transition(based, "ok", True),
        admitted_pairs=transition(based, "ok", False),
        full_useful_pairs=transition(based, "full", True),
        arms={arm: by_arm(based, arm) for arm in feed.ARMS},
    )


def summarize(rows):
    expected = [(day, book) for day in feed.DAYS for book in feed.BOOKS]
    feed.require([(r["day"], r["book"]) for r in rows] == expected, "Календарь состояний")
    groups = {"ALL": rows, **{book: [r for r in rows if r["book"] == book] for book in feed.BOOKS}}
    cohorts = (*COHORTS, "MIXED") if any(r["cohort"] == "MIXED" for r in rows) else COHORTS
    summaries = {
        cohort: {
            book: {str(d): table([r for r in data if r["cohort"] == cohort], d) for d in feed.RADII}
            for book, data in groups.items()
        }
        for cohort in cohorts
    }
    return dict(
        scope=dict(states=len(rows), months=len(feed.DAYS)),
        coverage={
            book: [dict(K=k, J=j, states=n)
                   for (k, j), n in sorted(Counter(r["statuses"] for r in data).items())]
            for book, data in groups.items()
        },
        r150_control=dict(states=sum(r["checked_r150"] for r in rows)),
        cohorts=summaries,
    )


def section(summary):
    unknown = summary["cohorts"]["UNKNOWN"]
    groups = {book: series[PRIMARY] for book, series in unknown.items()}
    total = groups["ALL"]
    counts = total["arms"]

    def main_line(label, get):
        return f"| {label} | " + " | ".join(str(get(r)) for r in groups.values()) + " |"

    fields = (
        ("Основной знаменатель", lambda r: r["states"]),
        ("Разных месяцев в знаменателе", lambda r: r["months"]),
        ("Полезное действие хотя бы у одного плана, месяцев", lambda r: r["useful_pairs"]["months_with_any"]),
        ("Оба с ненулевым допуском", lambda r: r["useful_pairs"]["cells"]["both"]),
        ("Только K", lambda r: r["useful_pairs"]["cells"]["only_K"]),
        ("Только J", lambda r: r["useful_pairs"]["cells"]["only_J"]),
        ("Ни один", lambda r: r["useful_pairs"]["cells"]["neither"]),
    )
    actions = (
        ("Ненулевые допуски", "useful"),
        ("Разных месяцев с ненулевым допуском", "useful_months"),
        ("Допустимые пустые пакеты", "admitted_empty"),
        ("Ненулевые допуски при полной продаже", "full_useful"),
        ("Пропущенные нарушения лимита выпуска при общей крайности", "issuer_missed_by_common_ends"),
        ("Ложные допуски при общей крайности", "false_admissions_by_common_ends"),
    )
    by_kind = dict(BUY="Только покупки", SELL="Только продажи", MIXED="Обе стороны")
    mode_lines = []
    constraint_lines = []
    for radius in feed.RADII:
        d = str(radius)
        r = unknown["ALL"][d]
        for arm in feed.ARMS:
            comp = r["arms"][arm]
            bounds = [str(comp["failed_checks"][key]) for key in feed.CHECKS]
            constraint_lines.append(f"| {100 * radius}% | {arm} | " + " | ".join(bounds) + " |")
            mode_lines.append(
                f"| {100 * radius}% | {arm} | {comp['useful']} из {r['states']} | "
                f"{comp['admitted_empty']} | {comp['full_useful']} | {comp['issuer_missed_by_common_ends']} | "
                f"{comp['false_admissions_by_common_ends']} |"
            )
    other_lines = [
        f"| {cohort} | {r['states']} | {r['months']} | {r['arms']['K']['useful']} | {r['arms']['J']['useful']} |"
        for cohort in summary["cohorts"] if cohort != "UNKNOWN"
        for r in [summary["cohorts"][cohort]["ALL"][PRIMARY]]
    ]
    hypothesis = (
        "Условное действие K найдено на каждом из трех счетов"
        if all(groups[b]["arms"]["K"]["useful"] for b in feed.BOOKS)
        else "Основная гипотеза о ненулевом действии K на каждом счете отклонена"
    )
    if not all(groups[b]["states"] for b in feed.BOOKS):
        hypothesis = "Для общего вывода по счетам остается UNKNOWN"
    coverage_finding = (
        f"Это {counts['K']['useful_pct']:.2f}% для K на {counts['K']['useful_months']} разных месяцах "
        f"и {counts['J']['useful_pct']:.2f}% для J на {counts['J']['useful_months']} разных месяцах"
    ).replace(".", ",") if total["states"] else "Основной знаменатель отсутствует"
    issuer_alone = {
        arm: sum(p["states"] for p in counts[arm]["failure_patterns"] if tuple(p["checks"]) == ("issuer",))
        for arm in feed.ARMS
    }
    missed = sum(
        unknown["ALL"][str(d)]["arms"][arm]["issuer_missed_by_common_ends"]
        for d in feed.RADII for arm in feed.ARMS
    )
    return "\n".join([
        "# Что можно сделать с известной частью портфеля",
        "",
        "Неизвестные позиции сохраняются в капитале и ограничениях как замороженная часть. Заявки возможны только по известным оценкам. При изменении замороженной части меняются капитал, лимиты 10% и 80% после комиссии и обязательство сегодняшнего годового старта. Касса до покупки и прежние обязательства фиксированы",
        "",
        f"При отклонении оценок на 10% в каждую сторону полезный пакет K допущен в {counts['K']['useful']} из {total['states']} прежних UNKNOWN, J - в {counts['J']['useful']} из {total['states']}. Считаем только пакеты с ненулевой известной заявкой. {hypothesis}",
        "",
        coverage_finding,
        "",
        "| Показатель при 10% | Все счета | H | B | M |",
        "| --- | ---: | ---: | ---: | ---: |",
        *(main_line(label, get) for label, get in fields),
        *(main_line(f"{arm}, {label}", lambda r: r["arms"][arm][key])
          for arm in feed.ARMS for label, key in actions),
        *(main_line(f"{arm}, {label}", lambda r: r["arms"][arm]["admitted_types"][key])
          for arm in feed.ARMS for key, label in by_kind.items()),
        "",
        "Знаменатель по счету включает все прежние UNKNOWN этого счета. Счета на одном месяце зависимы, поэтому число разных месяцев приводится отдельно. Остальные статусы R150 учитываются в своих группах",
        "",
        "| Другие статусы при 10% | Состояний | Разных месяцев | Ненулевые K | Ненулевые J |",
        "| --- | ---: | ---: | ---: | ---: |",
        *other_lines,
        "",
        f"На {summary['r150_control']['states']} состояниях без замороженной части запасы при нулевом радиусе совпали с R150",
        "",
        "## Границы оценок и исполнений на основной группе",
        "",
        "| Радиус | План | Ненулевые допуски | Пустые допуски | Ненулевые при полной продаже | Пропущен лимит выпуска | Ложный допуск |",
        "| ---: | --- | ---: | ---: | ---: | ---: | ---: |",
        *mode_lines,
        "",
        "| Радиус | План | Касса | Ближайший срок | Прежние старты | Новый старт | Лимит выпуска | Лимит акций |",
        "| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        *constraint_lines,
        "",
        f"При отклонении 10% один только лимит выпуска блокирует {issuer_alone['K']} пакетов K и {issuer_alone['J']} пакетов J. Нарушения по столбцам могут относиться к одному и тому же плану. Сводка сохраняет точные сочетания. При гарантии полного исполнения продаж число ненулевых допусков растет на {counts['K']['full_only_useful']} у K и на {counts['J']['full_only_useful']} у J при прежнем диапазоне оценок",
        "",
        f"На основной выборке проверка двух общих крайних оценок дала {missed} пропущенных нарушений лимита выпуска суммарно по двум планам и трем радиусам. Ложный допуск всего пакета возникает, когда пропуск нарушения сочетается с прохождением остальных пяти точных запасов",
        "",
        "Для известного выпуска худшая концентрация получается при нижних оценках всей замороженной части. Для замороженного выпуска его собственная оценка находится наверху диапазона, остальные - внизу. На вымышленном счете на 100 USD заморожено 40 USD, в том числе 9 USD в крупнейшем выпуске. При отклонении 10% и одновременном повышении всех оценок этот выпуск стоит 9,90 USD при лимите около 10,40 USD. Если вырастет только его оценка, а остальные снизятся, лимит составит около 9,78 USD. Точная проверка дает отказ",
        "",
        "Проверка условна для заданных интервалов и последующего выхода. Цены замороженных бумаг, фактическое исполнение и годовой VaR остаются UNKNOWN",
    ]) + "\n"


def write(output, summary):
    output.mkdir()
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    records = []
    for cohort, group in summary["cohorts"].items():
        for book, series in group.items():
            for d, r in series.items():
                record = dict(cohort=cohort, book=book, radius=d, states=r["states"], months=r["months"], status=r["status"])
                for mode in ("useful_pairs", "full_useful_pairs"):
                    record.update({f"{mode}_{key}": value for key, value in r[mode]["cells"].items()})
                    record[f"{mode}_months_with_any"] = r[mode]["months_with_any"]
                for arm, counts in r["arms"].items():
                    record.update({f"{arm}_{key}": value for key, value in counts.items() if not isinstance(value, (dict, list))})
                records.append(record)
    with (output / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    feed.require(root.resolve() == HERE.parents[4], "Корень копии")
    write(output, summarize([observe(row) for row in feed.walk(data)]))
