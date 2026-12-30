"""Раздел главы по временной доступности и устойчивому ключу выпуска."""


def count(value):
    return f"{value:,}".replace(",", " ")


def rate(numerator, denominator):
    return f"{100 * numerator / denominator:.3f}".replace(".", ",")


def _version(record):
    if record is None:
        return "UNKNOWN"
    return f"v{record['rev']}, шаг {record['published']}"


def _lag_rows(summary):
    groups = summary["undated_groups"]
    for row in summary["undated_triples"]:
        lag = row["lag"]
        left, right, event = [group["different"] for group in groups if group["lag"] == lag]
        yield f"| {lag} | {count(row['checked'])} | {row['different']} | {left} | {right} | {event} |"


def _x00_rows(views):
    for view in views:
        if view["end"] != 300:
            continue
        left = view["left"]["selected"]
        right = view["right"]["selected"]
        event = view["event"]["selected"]
        before = view["left"]["visible"]
        left_text = (f"{_version(before[-1])} отдельно" if left is None and before
                     else _version(left))
        completeness = event["complete"] if event is not None else "UNKNOWN"
        yield f"| {view['asof']} | {left_text} | {_version(right)} | {_version(event)} | {completeness} |"


def render(summary, views):
    checks = summary["checks"]
    tape = summary["tape"]
    groups = summary["undated_groups"]
    affected = sum(row["different"] for row in summary["undated_triples"])
    early_rows = sum(row["premature_record"] for row in groups)
    early_revisions = sum(row["premature_revision"] for row in groups)
    first = summary["first_undated_difference"]
    safe, early = first["selected"], first["undated"]
    ticker = summary["ticker_joins"]
    correct_pairs = sum(row["stable_pairs"] for row in ticker)
    missed_pairs = sum(row["lost_rename"] for row in ticker)
    false_pairs = sum(row["false_ticker_pairs"] for row in ticker)
    alias = summary["ticker_history"]
    lines = [
        "# Датированные версии цен и событий при подготовке обучающей выборки",
        "",
        "У цены и события есть шаг действия и шаг, на котором запись становится известна. На дату сборки u беру запись "
        "по виду сообщения, постоянному ключу выпуска и шагу действия m. Учитываю только m ≤ u и публикацию ≤ u. "
        "Из доступных редакций выбираю последнюю целиком. Для признака на дату сигнала u равен дате сигнала. "
        "При повторной сборке метки u может быть позже конца интервала. До конца интервала его тройка недоступна",
        "",
        f"На искусственной ленте из 24 выпусков за 600 шагов к концу опубликовано {count(tape['published'])} "
        f"сообщения, из них {count(tape['quotes'])} отметки Q и {count(tape['events'])} событий E. "
        f"Повторных редакций среди них {tape['revisions']}. Все {count(checks['reference'])} троек "
        "совпали с эталоном по номерам редакций. При обращении порядка ленты на тех же запросах совпали полные записи. "
        f"После физической отсечки по публикации на шагах 299, 300, 301, 302 и 599 совпали "
        f"{checks['physical_prefix']} представлений, включая запросы до завершения интервала",
        "",
        "### Что знает сборка по X00 в интервале 299-300",
        "",
        "| Шаг сборки | Q299 | Q300 | E300 | Полнота E300 |",
        "|---:|---|---|---|---:|",
        *_x00_rows(views),
        "",
        "На шаге 299 начальная отметка известна отдельно, а все три компонента ответа для незавершенного "
        "интервала пусты. На шаге 301 известны цены 10 000 и 5 500 условных центов и первая редакция события "
        "с двумя новыми акциями и правом на 400 условных центов на старую акцию. Полнота этой редакции равна 0. "
        "Пересчет метки по этим полям преждевременен. На шаге 302 выходит редакция с теми же суммами "
        "и полнотой 1. Подтверждение полноты имеет собственную дату доступности",
        "",
        "### Ошибка без проверки публикации",
        "",
        "Сравнение берет последнюю редакцию того же вида, ключа и месяца без отсечки по публикации. "
        "Задержка в таблице равна разности между шагом сборки и концом интервала. Последние интервалы входят "
        "только в группы задержек, для которых в ленте еще есть шаг сборки",
        "",
        "| Задержка, шагов | Проверено троек | Изменено троек | Q начала | Q конца | E |",
        "|---:|---:|---:|---:|---:|---:|",
        *_lag_rows(summary),
        "",
        f"Изменились {affected} из {count(checks['reference'])} троек ({rate(affected, checks['reference'])}%). "
        f"Из изменений {early_rows} приходятся на подстановку еще неизвестного сообщения, "
        f"остальные {early_revisions} - на подстановку будущей редакции уже известного сообщения. Первое расхождение по времени сборки "
        f"возникает у {first['key']} на шаге {first['asof']}. У события E{first['month']} известна редакция "
        f"{safe['rev']} с денежной частью {safe['cash']}. Выбор без времени берет редакцию {early['rev']} "
        f"с {early['cash']} условными центами на старую акцию из публикации {early['published']}. "
        "Совпадение всех троек через два шага характеризует только задержки этой ленты",
        "",
        "### Ошибка при соединении по обозначению",
        "",
        f"В {count(correct_pairs)} парах, где на обеих соседних датах известны отметки одного ключа, "
        f"равенство обозначений теряет {missed_pairs} пар. Это две смены обозначения, каждая наблюдается "
        f"при трех шагах сборки. Ложных совпадений разных ключей на соседних датах {false_pairs}, "
        f"одновременных коллизий на закрытии {summary['ticker_collisions']['groups']}",
        "",
        "| Ключ | Смена обозначения | Первый шаг под новым обозначением | Доступно отметок к концу | Потеря при фильтре по первому обозначению |",
        "|---|---|---:|---:|---:|",
    ]
    for row in alias["original_ticker_filter"]:
        lines.append(
            f"| {row['key']} | {row['original_ticker']} → {row['new_ticker']} | "
            f"{row['first_changed_month']} | {row['all_quotes']} | {row['lost_if_original_only']} |"
        )
    for row in alias["false_continuations"]:
        lines.extend((
            "",
            f"В срезе на шаге 599 повторно использовано {alias['reused_tickers']} обозначение "
            f"из {alias['observed_tickers']}. Соединение последовательных наблюдений по одному обозначению "
            f"через пропуски склеивает {row['left_key']} на шаге {row['left_month']} и {row['right_key']} "
            f"на шаге {row['right_month']} под именем {row['ticker']} через {row['gap']} шагов. "
            "Постоянные ключи показывают два выпуска",
        ))
    lines.extend((
        "",
        "Модуль устанавливает, какая запись доступна в конкретный момент, и сохраняет неполные записи для "
        "проверки допустимости метки. Эксперимент охватывает только искусственные цены и события. "
        "Идентификация реальных бумаг, ширина пригодной рыночной выборки и результат счета из него не следуют. "
        "Допуск к рынку STOP, рыночный результат UNKNOWN, пройдено 0 рыночных лет",
        "",
        "[Отсечки публикаций](cuts.csv) | [Ошибки по группам](undated_groups.csv) | [Проверка усечений](prefix_check.csv)",
        "",
        "[Соседние отметки](ticker.csv) | [Повтор обозначения](ticker_reuse.csv) | [Потери при смене обозначения](ticker_anchors.csv)",
        "",
    ))
    return "\n".join(lines)
