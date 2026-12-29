"""Материал ВКР из точных расчетных таблиц R99"""

from fractions import Fraction


def show(value, digits: int = 0) -> str:
    if value in ("", None, "UNKNOWN"):
        return "UNKNOWN"
    return format(Fraction(value), f",.{digits}f").replace(",", " ").replace(".", ",")


def usd(micro, digits: int = 6) -> str:
    return show(Fraction(micro) / 1_000_000, digits) if micro not in ("", None) else "UNKNOWN"


def threshold_table(rows: list[dict]) -> str:
    lines = [
        "| Год | Сторона | Исполнений | Ложных допусков по средней | Макс. порог по средней, USD | Макс. порог по последней, USD | Макс. порог первого уровня, USD |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        side = "Покупки" if row["side"] == "BUY" else "Продажи"
        values = [show(row[name]) for name in ("recorded", "average_false_pass", "max_average_usd", "max_worst_usd", "max_first_usd")]
        lines.append(f"| {row['year']} | {side} | {' | '.join(values)} |")
    return "\n".join(lines)


def witness_text(stats: dict) -> str:
    row = stats["largest_depth_gap"]
    if row is None:
        return "Среди подтвержденных записей свидетельство с меньшим порогом по средней не установлено"
    return (
        f"Один из максимальных разрывов дает запись {row['security_id']} книги {row['model']} "
        f"на исполнении {row['execution']}. Записанное количество составляет {show(row['recorded_shares'])} шт. "
        f"При исходной цене {show(Fraction(row['price_cents'], 100), 2)} USD лимит составляет "
        f"{show(Fraction(row['limit_cents'], 100), 2)} USD. При глубине {show(row['average_usd'])} USD доступна "
        f"{show(row['shares_per_level'])} акция на уровень. Средняя цена "
        f"{show(Fraction(row['average_cents']) / 100, 4)} USD проходит лимит. Цена последней акции "
        f"{show(Fraction(row['last_cents'], 100), 2)} USD превышает его на "
        f"{show(row['limit_breach_bp'], 6)} б.п. от исходной цены. Последняя цена хуже средней на "
        f"{show(row['last_minus_average_bp'], 6)} б.п., а у лимита доступно {show(row['covered_at_average'])} акций "
        f"и недостает {show(row['short_at_average'])}. Проверка средней занижает требование к глубине на "
        f"{show(row['depth_gap_usd'])} USD, с {show(row['worst_usd'])} до {show(row['average_usd'])} USD. "
        f"Для всей заявки на первой цене требуется {show(row['first_usd'])} USD. [Все свидетели](average_errors.csv)"
    )


def point_table(rows):
    lines = [
        "| Год | Точка | Глубина на сторону, USD | Полностью | Частично | Заблокировано | Недостает акций | Годовая проверка |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for row in rows:
        if row["case"] not in {"D100", "BELOW", "EQUAL"}:
            continue
        values = " | ".join(show(row[k]) for k in ("x", "full", "partial", "blocked", "short_shares"))
        lines.append(f"| {row['year']} | {row['case']} | {values} | {row['annual_status']} |")
    return "\n".join(lines)


def below_text(rows):
    below = [r for r in rows if r["case"] == "BELOW"]
    zero = [r["year"] for r in below if r["short_shares"] == 0 and r["annual_status"] == "FAIL"]
    short = [f"{r['year']} - {show(r['short_shares'])} шт." for r in below
             if r["short_shares"] is not None and r["short_shares"] > 0]
    result = []
    if zero:
        result.append(f"При уменьшении минимальной совместимой одинаковой глубины на один USD в {' и '.join(zero)} "
                      "все записанные количества проходят ценовой тест. Совместное условие получает FAIL")
    if short:
        result.append(f"Нехватка акций при таком уменьшении глубины наблюдается в следующих годах - {', '.join(short)}")
    if not result:
        result.append("Доступность при уменьшении глубины показана в строках BELOW")
    return ". ".join(result) + ". [Суммы по точкам](points_summary.csv)"


def controls_text(tables):
    rows = tables["depth"]
    traced = next((r for r in rows if (r["year"], r["case"], r["model"], r["side"]) == ("2020", "D100", "B", "BUY")), {})
    if not traced or traced.get("realized_price_bp") in ("", None):
        return "Удельный расход для выбранной контрольной стороны UNKNOWN"
    return (
        f"Для покупок B в 2020 при глубине 100 USD на уровень полностью обеспечены {traced['full']} из "
        f"{traced['recorded']} записанных заявок, недостает {show(traced['short_shares'])} акций по всем записям. "
        f"По полностью обеспеченной части ценовой сдвиг составляет {show(traced['realized_price_bp'], 6)} б.п. "
        f"от ее исходного номинала {usd(traced['full_nominal_micro'], 2)} USD, добавка к комиссии "
        f"{usd(traced['full_fee_delta_micro'])} USD. Эта точка описывает требования заявок. "
        "[Все точки, стороны и книги](depth.csv)"
    )


def annual_text(tables):
    admitted = [r for r in tables["annual_points"] if r["status"] == "PASS"]
    summaries = []
    for year in ("2019", "2020", "2021"):
        rows = [r for r in admitted if r["year"] == year]
        if rows:
            summaries.append(f"{year} - {', '.join(sorted({r['leaders'].replace('=', ' = ') for r in rows}))}")
    if not summaries:
        return "Среди переданных точек сравнимого годового результата нет. [Годовые проверки](annual_points.csv)"
    return (
        f"Годовой капитал вычислен только для {len(admitted)} именованных точек с подтвержденными условиями. "
        f"Лидеры в этих точках по годам - {', '.join(summaries)}. Имена с одинаковой глубиной "
        "дают одну и ту же проверку. Для вывода о всей области требуется отдельная проверка всех допустимых пар. "
        "[Годовые проверки и разности капиталов](annual_points.csv)"
    )


def section(stats: dict, tables: dict) -> str:
    recorded = stats["level_statuses"].get("OK", 0)
    missing = sum(r["reason"] == "NO_OWN_EXECUTION_RECORD" for r in tables["levels"])
    return rf"""## Глубина по последней цене и ошибка проверки по средней

Сколько встречного объема на уровне требуется для прежнего количества акций? Используем {recorded} записей модельного исполнения в отдельных архивных книгах США 2019, 2020 и 2021 годов. У {missing} подач исход исполнения UNKNOWN. Глубина $D$ задана в USD на один уровень одного выпуска по исходной цене. Для покупок и продаж используются отдельные параметры. Книги используют эти параметры как независимые альтернативы. Цены лестницы условные

### Три минимальные глубины

При цене $C$ в центах на уровне доступны $k=\lfloor100D/C\rfloor$ акций. Шаг цены $h=\lceil C/10000\rceil$ центов, количество заявки равно $n$. Если ценовой запас до лимита равен $g$ центов, для всей заявки по последней цене нужно $k\ge\lceil n/L\rceil$, где $L=1+\lfloor g/h\rfloor$. В архиве лимиты положительные, поэтому для продажи это условие сохраняет положительность цены. При $k=0$ доступное количество равно нулю. Для всей заявки на первом уровне нужно $k\ge n$. Минимальная целая глубина при каждом требуемом $k$ равна $\lceil Ck/100\rceil$ USD

Для проверки средней цены сумма номеров уровней при $n=ak+r$ равна $S=k a(a-1)/2+ar$. Требуется $hS\le ng$. При продаже дополнительно проверяем положительность цены последней акции. Сумма $S$ равна максимуму $an-ka(a+1)/2$ по целым $0\le a\le n$, поскольку соседняя разность равна $n-k(a+1)$. Поэтому для каждого $a\ge1$ требуем $ka(a+1)\ge2(an-\lfloor ng/h\rfloor)$. Максимум соответствующих целочисленных нижних границ дает минимальное $k$ по средней с учетом требования положительности. [Пороги каждого количества](levels.csv)

У {stats['average_false_pass']} записанных заявок средняя цена допускает глубину, недостаточную по последней акции. В таблице приведены максимумы по стороне и году. Совпадение максимумов группы совместимо с разными порогами отдельных заявок

{threshold_table(tables['threshold_summary'])}

{witness_text(stats)}

### Что достаточно на проверенных точках

По лимиту доступны $\min(n,kL)$ акций. Полные, частичные и заблокированные записи считаются раздельно, а цена и комиссия суммируются только по полностью обеспеченным заявкам. Средний сдвиг до комиссии равен $10\,000$ ценовых расходов, деленных на их исходный номинал в тех же денежных единицах. Комиссия меняется на 3 б.п. от изменения номинала по стороне сделки. Вне опубликованной совместной области результаты показывают требования отдельных заявок

{point_table(tables['points_summary'])}

{below_text(tables['points_summary'])}

{controls_text(tables)}

{annual_text(tables)}

Проверка применима к фиксированному архивному количеству и искусственному встречному объему. Реальный стакан, фактическое исполнение и последующие решения остаются UNKNOWN
"""
