"""Материал о локальных отказах и общем горизонте сравнения."""

from decimal import Decimal

from prefix import PAIR_KEYS


def usd(micro):
    whole, units = divmod(abs(micro), 1_000_000)
    head = f"{whole:,}".replace(",", " ")
    tail = f",{units:06d}".rstrip("0") if units else ""
    return ("-" if micro < 0 else "") + head + tail


def bp(number):
    return f"{Decimal(number):.10f}".replace(".", ",")


def section(summary):
    if summary["status"] != "OK":
        issue = summary["issue"]
        return (
            "# Локальная остановка счета\n\n"
            f"Статус {issue['status']} по ключу {issue['key']}. "
            f"Зависимая часть {issue['scope']}. Причина {issue['reason']}\n"
        )
    static = summary["static"]
    aug = static["august_2021_boundary"]
    examples = summary["synthetic"]
    rows = []
    for year, item in examples["years"].items():
        diffs = summary["main_log_diff_bp"][year]
        rows.append(
            f"| {year} | {item['last_date']} | {item['transitions']} | "
            + " | ".join(bp(diffs[pair]) for pair in PAIR_KEYS)
            + f" | {item['first_break']} |"
        )
    a = examples["years"]["2019"]
    nav, own = a["common_nav_micro"], a["last_own"]
    paid = examples["dividend_access_example"]
    exit_ = examples["mandatory_exit_gate_example"]
    return rf"""# Локальная остановка счета и последняя общая дата

На входах разработки проверены {static['slices']} дневных перечня ключей, по 252 перехода для отдельных стартов 2019 и 2021 годов. На {static['changed_membership']} границах окон меняется множество активных выпусков, а на {static['changed_cumulative_ids']} меняется и накопленный перечень. Срез на {aug['closing_date']} принадлежит сигналу {aug['old_signal']}. Дополнительный состав с признаком замены действует с нового сигнала, первая дневная сессия этого окна {aug['first_new_day']}. Между двумя списками вышло {aug['removed_count']} и вошло {aug['added_count']} выпусков, из них {aug['premature_cumulative_additions']} еще отсутствовали в накопленном запросе. Подмена активного списка на закрытии старого окна дает STOP при сверке кодов по 16 рангам. Все {static['physical_prefix_matches']} граничных срезов совпали после физического удаления будущих строк. Перестановка {static['reordered_matches']} запросов сохранила хеши

## От какого поля зависит счет

На закрытии цена нужна для каждой входящей позиции и каждой подачи. В первом вымышленном старте пропуск цены CUSIP.ZZ0000001 на 04.01.2019 дает UNKNOWN у H с входящим остатком. B и M подтверждают тот же день по собственным позициям. У них этот код отсутствует в позициях и подачах. При неподдержанном событии по выпуску с нулевой входящей позицией нового права нет, а при положительной позиции соответствующая операция останавливается

Для вымышленной обязательной продажи на {exit_['failed_exit_date']} известная цена ниже лимита сохраняет остаток. Книга подтверждает еще {exit_['additional_confirmed_sessions']} сессий до {exit_['confirmed_close']} при наличии нужных полей, а сохраненный отказ блокирует новое решение. При пропуске требуемой цены в день той же подачи результат UNKNOWN и подтверждено только предыдущее закрытие. В отдельной вымышленной проверке выплата {usd(paid['paid_micro'])} USD отражается на закрытии {paid['payment_date']}. Для сигнала доступно {usd(paid['cash_for_decision_micro'])} USD, в кассе закрытия {usd(paid['cash_at_close_micro'])} USD. Выплата становится доступна {paid['available_open']} на открытии

## Сравнение после расходов на одном горизонте

Пусть $n_p$ - число переходов книги $p$ в ее непрерывном префиксе с положительными подтвержденными оценками NAV. Общая граница трех книг $d_T$ соответствует $T=\min(n_H,n_B,n_M)$. При $T>0$ сравниваем

$$
\Delta_{{i,j}}(T)=10^4 \left[\ln\left(\frac{{V_i(d_T)}}{{V_i(d_0)}}\right)
-\ln\left(\frac{{V_j(d_T)}}{{V_j(d_0)}}\right)\right]
$$

Для каждого отношения знаменатель - собственный начальный капитал книги. При нуле переходов разность UNKNOWN. Пары с более длинным подтвержденным участком сохраняются отдельно для диагностики

| Старт | Общая дата | Переходы | H-B, б.п. | H-M, б.п. | B-M, б.п. | Первый разрыв |
|---|---|---:|---:|---:|---:|---|
{chr(10).join(rows)}

На общей дате {a['last_date']} вымышленного старта 2019 года H, B и M имеют {usd(nav['H'])}, {usd(nav['B'])} и {usd(nav['M'])} USD. H опережает B на {bp(summary['main_log_diff_bp']['2019']['H-B'])} б.п. Если взять H на {own['H']['date']}, а B на {own['B']['date']} с NAV {usd(own['B']['nav_micro'])} USD, разность H-B меняет знак и составляет {bp(a['naive_mismatched_H_B_bp'])} б.п. Смена даты сравнения в этом примере меняет порядок трех оценок

Срезы разработки показывают состав запроса. Остановки, денежные суммы и порядок книг в примерах получены только на вымышленных подачах. Рыночные результаты и годовое сравнение для 2019 и 2021 годов остаются UNKNOWN
"""
