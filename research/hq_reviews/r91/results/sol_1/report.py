"""Вывод по трем стартам, краям и смене имен при том же количестве"""

from collections import Counter

from composition import Edges, Run, Study, edges
from inputs import MANIFEST_HASH, MODELS, REVISION, Start
from tables import codes, edge_values, end_movements, exact, percent, screen


def describe_run(start: Start, run: Run | None) -> dict:
    if run is None:
        return dict(closes=0, start="", end="")
    return dict(closes=run.closes, start=start.closes[run.start].date, end=start.closes[run.end].date)


def describe_edges(row: Edges) -> dict:
    metrics = ("year_mean", "core_mean", "opening_mean", "closing_mean", "year_minus_core",
               "opening_shift", "closing_shift", "opening_contribution", "core_contribution", "closing_contribution")
    numbers = edge_values(row)
    return dict(defined=dict(year=row.total.known, core=row.core.known, opening=row.head.known, closing=row.tail.known),
                different=dict(year=row.total.unequal, core=row.core.unequal, opening=row.head.unequal,
                               closing=row.tail.unequal),
                metrics_pct={name: percent(value) for name, value in zip(metrics, numbers, strict=True)},
                metrics_ratio_exact={name: exact(value) for name, value in zip(metrics, numbers, strict=True)},
                head_into_core_left_only=sorted(row.head_persistent[0]), head_into_core_right_only=sorted(row.head_persistent[1]),
                core_into_tail_left_only=sorted(row.tail_persistent[0]), core_into_tail_right_only=sorted(row.tail_persistent[1]))


def yearly_summary(study: Study) -> dict:
    start = study.start
    head, tail = start.windows[0], start.windows[-1]
    same_count = []
    quantity_only = []
    resizing = 0
    for window in start.windows:
        for i, model in enumerate(MODELS):
            change = end_movements(start, window, i)
            kinds = Counter(move.kind for move in change)
            entrants, exits = kinds["ENTRY"], kinds["EXIT"]
            revised = kinds["RETAINED_INCREASE"] + kinds["RETAINED_DECREASE"]
            condition = dict(window=window.name, end=start.closes[window.end].date, model=model)
            if entrants and entrants == exits:
                same_count.append(dict(**condition, entries=entrants, exits=exits,
                                       retained=sum(move.before > 0 and move.after > 0 for move in change)))
            if revised:
                resizing += 1
                if not (entrants or exits):
                    quantity_only.append(dict(**condition, changed_retained=revised))
    archive_tail = start.closes[tail.start + 1:tail.end + 1]
    tail_quantity_changes = {model: sum(cl.books[i].pre != cl.books[i].post for cl in archive_tail)
                             for i, model in enumerate(MODELS)}
    by_pair = {}
    for history in study.pairs:
        head_tail = describe_edges(edges(start, history))
        runs = {}
        for name in ("YEAR", "CORE"):
            stats = history.stats(name)
            runs[name] = dict(equal_closes=stats.equal, equal_run=describe_run(start, stats.equal_run),
                              fixed_run=describe_run(start, stats.fixed_run))
        by_pair[history.pair] = dict(**head_tail, runs=runs,
                                    year_end_equals_core_end=history.daily[tail.end] == history.daily[tail.start])
    return dict(closes=len(start.closes), transitions=len(start.closes) - 1, boundaries=len(start.boundaries),
                start=start.closes[head.start].date, first_operations=start.closes[head.end].date,
                last_operations=start.closes[tail.start].date, end=start.closes[tail.end].date,
                tail_quantity_change_closes=tail_quantity_changes, same_count_name_replacements=same_count,
                quantity_only_at_boundaries=quantity_only, windows_with_retained_resizing=resizing, pairs=by_pair)


def summary(studies: list[Study], hashes: dict[str, str]) -> dict:
    years = {study.start.year: yearly_summary(study) for study in studies}
    checks = sum(len(study.start.closes) * len(MODELS) for study in studies)
    empty_union = sum(item.result is None for study in studies for pair in study.pairs for item in pair.daily)
    return dict(status="OK", market_use="STOP", input_revision=REVISION, declared_input_manifest_sha256=MANIFEST_HASH,
                inputs=hashes, screen_rows=sum(1 for _ in screen(studies)), post_count_checks=checks,
                empty_union_in_daily=dict(status="UNKNOWN", reason="EMPTY_UNION", rows=empty_union),
                boundaries_checked=sum(len(study.start.boundaries) * len(MODELS) for study in studies), years=years,
                same_count_name_replacements=sum(len(row["same_count_name_replacements"]) for row in years.values()))


def ru(text: str) -> str:
    return text.replace(".", ",") if text else "UNKNOWN"


def section(studies: list[Study], data: dict) -> str:
    rows = []
    for study in studies:
        year = study.start.year
        setup = data["years"][year]
        for history in study.pairs:
            row = setup["pairs"][history.pair]
            m = row["metrics_pct"]
            marks = [ru(m[name]) for name in ("year_mean", "core_mean", "opening_shift", "closing_shift", "year_minus_core")]
            rows.append(f'| {year} | {history.pair} | {row["defined"]["year"]} / {row["defined"]["core"]} | '
                        + " | ".join(marks) + " |")
    overlap_table = "\n".join(rows)
    sample = studies[0].start
    b = sample.windows[1]
    changes = end_movements(sample, b, MODELS.index("B"))
    entered = [move for move in changes if move.kind == "ENTRY"]
    removed = [move for move in changes if move.kind == "EXIT"]
    kept = [move for move in changes if move.before > 0 and move.after > 0]
    retained = kept[0]
    resized_issue = next(move for move in end_movements(sample, b, MODELS.index("H"))
                         if move.security_id == "CUSIP.65473P105")
    last_setup = data["years"]["2021"]
    bh21 = last_setup["pairs"]["B-H"]["metrics_pct"]
    runs_21 = last_setup["pairs"]["H-M"]["runs"]["YEAR"]
    run, fixed = runs_21["equal_run"], runs_21["fixed_run"]
    hms = [data["years"][year]["pairs"]["H-M"] for year in ("2019", "2020", "2021")]
    tail_averages = ", ".join(ru(row["metrics_pct"]["closing_mean"]) + "%" for row in hms)
    core_runs = ", ".join(str(row["runs"]["CORE"]["equal_run"]["closes"]) for row in hms)
    fixed_runs = ", ".join(str(row["runs"]["CORE"]["fixed_run"]["closes"]) for row in hms)
    old_end = "/".join(str(len(book.post)) for book in studies[0].start.closes[-1].books)
    new_start = "/".join(str(len(book.post)) for book in studies[1].start.closes[0].books)
    resized = sum(row["windows_with_retained_resizing"] for row in data["years"].values())
    return f"""# Состав книг на краях годового опыта

В старой условной версии США сопоставляем три независимых старта 2019, 2020 и 2021 годов. Набор книги на закрытии состоит из выпусков с положительным остатком post после операций. Сверены {data["post_count_checks"]} состояний по счетчику дневного архива R70 и таблице сессий R79. Пустое начало каждого старта подтверждено отдельно. На 31.12.2019 в конце старта 2019 в H, B и M было {old_end} позиций, а в начале старта 2020 на ту же дату было {new_start}. Ключ включает год старта. [Контракт](../../../CONTRACT.md), [проверенные границы](boundary_counts.csv)

## Когда число позиций скрывает смену бумаг

На 14 границах каждого старта восстановлены положительные количества по выпускам. В {data["same_count_name_replacements"]} из 117 сравнений соседних границ число имен совпало при смене состава. Например, в B между {sample.closes[b.start].date} и {sample.closes[b.end].date} было по {len(entered) + len(kept)} позиций. Вошли {len(entered)} бумаг, вышли {len(removed)}, сохранилась {retained.security_id} с количеством {retained.before} акций. На {resized} отрезках изменилось количество хотя бы одной сохраненной позиции. Например, на том же отрезке у H количество {resized_issue.security_id} уменьшилось с {resized_issue.before} до {resized_issue.after} акций. [Составы на границах](boundary_positions.csv), [движение по именам](position_changes.csv), [счетчики периодов](window_changes.csv)

## Что меняют первый и последний отрезки

Общность пары книг равна числу общих имен, деленному на число имен в объединении. Пустое объединение дает UNKNOWN. Для среднего берем каждое подтвержденное закрытие после начала окна до конца включительно. В полном году это {studies[0].start.all_windows()[0].transitions}, {studies[1].start.all_windows()[0].transitions} и {studies[2].start.all_windows()[0].transitions} закрытия, во внутреннем окне {studies[0].start.all_windows()[1].transitions}, {studies[1].start.all_windows()[1].transitions} и {studies[2].start.all_windows()[1].transitions}

Прибавка каждого края к внутреннему среднему равна разности среднего на этом крае и внутри окна, умноженной на долю известных закрытий края в годовом знаменателе. Сумма двух прибавок дает разность между годовым и внутренним средними. Процентные пункты в таблице относятся к общности имен

| Старт | Пара | Закрытий год / внутри | Весь год, % | Внутри, % | Вклад входа, п.п. | Вклад хвоста, п.п. | Год минус внутри, п.п. |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
{overlap_table}

Добавление краев снижает среднюю общность во всех девяти сравнениях. Самое сильное изменение у B-H в 2021 году. Вход дает {ru(bh21["opening_shift"])} п.п., хвост {ru(bh21["closing_shift"])} п.п., вместе {ru(bh21["year_minus_core"])} п.п. После последней партии количества во всех трех книгах сохранялись до конца каждого опыта. Поэтому конечные точки YEAR и CORE имеют одинаковые составы, а средние расходятся при добавлении декабрьских закрытий. На хвостах общность H-M равна {tail_averages} по трем стартам. Ни B-H, ни B-M не имели одинакового состава на закрытиях входа и хвоста. [Средние по окнам](overlap_windows.csv), [вклад краев и имена, сохранившие различие](edge_contributions.csv)

## Длительность совпадения составов

Наибольший непрерывный участок попарного совпадения H-M внутри окна длится {core_runs} закрытий по трем стартам соответственно. Если также потребовать неизменности самих общих имен, длительности составят {fixed_runs} закрытий. В 2021 году H и M совпадали на {run["closes"]} последовательных закрытиях с {run["start"]} по {run["end"]}, меняя наборы одновременно. Самый длинный участок с фиксированным общим набором занял {fixed["closes"]} закрытия с {fixed["start"]} по {fixed["end"]}. Для B-H и B-M совпадения непустых наборов за год отсутствуют. [Дневные пересечения](overlap_daily.csv), [длительность неизменного набора каждой книги](unchanged_book_runs.csv)

Экран показывает состав на конце выбранного окна. Средние и длительности относятся к последовательности архивных закрытий. Общность имен описывает состав без денежной оценки и без вывода о доходности стратегии. [Экран из 135 строк](screen.csv)
"""
