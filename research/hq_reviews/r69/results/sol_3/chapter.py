"""Фрагмент рукописи по вычисленным границам и доказательствам"""


def usd(micro):
    value = abs(micro)
    integer, fraction = divmod(value, 1_000_000)
    decimals = f"{fraction:06d}".rstrip("0").ljust(2, "0")
    sign = "-" if micro < 0 else ""
    return f"{sign}{integer:,}".replace(",", " ") + f",{decimals}"


def section(report, paths, thresholds, switches, synthetic):
    short_rows = [r for r in thresholds if r["first_short_lag"] is not None]
    joint = report["joint_first_short_lag"]
    first = next(r for r in short_rows if r["first_short_lag"] == joint)
    signal, model = first["signal"], first["model"]
    earlier, failed = [r for r in paths if r["signal"] == signal and r["model"] == model
                       and r["lag_sessions"] in (joint - 1, joint)]
    triggers = [r for r in switches if r["signal"] == signal and r["model"] == model and r["enters_at_crossing"]]
    event_detail = " и ".join(f"{r['security_id']} - {usd(r['amount_micro'])} USD" for r in triggers)
    single_effects = " и ".join(usd(r["margin_if_only_this_payment_restored_micro"]) for r in triggers)
    earned, held, paid, zero, _, open_last = synthetic

    lines = [
        "## Дивидендные права, свободная касса и устойчивость резерва",
        "",
        f"Для трех условных счетов США на горизонте {report['start']} - {report['end']} исходные пакеты сохраняют "
        f"покрытие резерва при общем сдвиге выплат до **{report['joint_last_ok_lag']} сессий включительно**. "
        f"При сдвиге на **{joint} сессий** первым возникает дефицит у {model} на сигнале {signal}. "
        "Число сессий отсчитывается от модельного закрытия, на котором выплата попала в кассу при нулевой задержке",
        "",
        "Пусть `s` - индекс закрытия сигнала, `p_j` - индекс закрытия исходной выплаты права `j`, `d_j` - ее сумма, "
        "`k` - одинаковая дополнительная задержка в торговых сессиях. Из сохраненной кассы `C(s)` вычитаем "
        "`D(s,k) = Σ d_j · 1{p_j ≤ s < p_j + k}`. Запас равен `C(s) − D(s,k) − R(s)`, где `R(s)` - записанный "
        "резерв покупок по лимиту с комиссией 3 б.п. Равенство нулю покрывает резерв. Платеж на закрытии сигнала "
        "учитывается уже для следующего пакета. Поступление на закрытии сессии исполнения не финансирует покупки этой сессии. "
        "Права, еще не погашенные в исходной кассе на сигнале, в `D` не входят. Продажи и сроки их расчета берутся "
        "из сохраненной кассы без сдвига",
        "",
        "Каждая положительная выплата увеличивает `D` ровно на одном шаге `k = s − p_j + 1`. Поэтому запас "
        f"монотонно убывает или сохраняется. Сверены {report['account_rows']} состояний, {report['accrual_rows']} "
        f"начислений и {report['paid_rows']} записей погашения по ключу счета, выпуска и даты права. "
        f"Проверены все 253 значения задержки для {report['packages']} пакетов. "
        f"У {report['affected_packages']} пакетов порог внутри диапазона. Остальные сохраняют резерв даже при 252 сессиях",
        "",
        "| Счет | Последний допустимый лаг | Первый недостаточный лаг | Первый сигнал | Худший запас при 252 сессиях, USD |",
        "| --- | ---: | ---: | --- | ---: |",
    ]
    for book in report["books"]:
        signals = ", ".join(book["first_short_signals"])
        lines.append(f"| {book['model']} | {book['last_ok_lag']} | {book['first_short_lag']} | {signals} | "
                     f"{usd(book['min_full_delay_margin_micro'])} |")
    lines.extend([
        "",
        "| Счет и сигнал | Первый недостаточный лаг | Запас за шаг до него, USD | Дефицит со знаком, USD |",
        "| --- | ---: | ---: | ---: |",
    ])
    for row in short_rows:
        lines.append(f"| {row['model']} {row['signal']} | {row['first_short_lag']} | "
                     f"{usd(row['last_ok_margin_micro'])} | {usd(row['first_short_margin_micro'])} |")
    lines.extend([
        "",
        f"На сигнале {signal} исходная касса {model} равна {usd(failed['signal_cash_micro'])} USD, резерв - "
        f"{usd(failed['reserve_micro'])} USD. При лаге {joint - 1} суммарно не поступило "
        f"{usd(earlier['withheld_plan_close_3_micro'] + earlier['withheld_other_micro'])} USD, запас равен "
        f"{usd(earlier['margin_micro'])} USD. На следующем шаге выпадают за границу сигнала два начисления от "
        f"{triggers[0]['origin']} с модельной датой выплаты {triggers[0]['paid_without_delay']}. "
        f"Суммы по выпускам {event_detail}. Касса снижается до {usd(failed['cash_after_delay_micro'])} USD. "
        f"Дефицит составляет {usd(-failed['margin_micro'])} USD. Возврат только одного из двух платежей дал бы "
        f"положительный запас {single_effects} USD соответственно. Для этого же пакета задержка только остальных "
        f"прав впервые нарушает резерв при {first['first_short_other_only_lag']} сессиях. Задержка только выплат "
        "PLAN_CLOSE_3 сохраняет резерв во всех 36 пакетах",
        "",
        "При полном признании суммы права задержка уменьшает кассу на `D` и увеличивает открытые права на ту же "
        "величину. NAV на сохраненном срезе совпадает при любом `k`. Для пакета с дефицитом это тождество состава "
        "стоимости на прежних объемах. Исполнимый путь после отказа в резерве не определен",
        "",
        "| Счет | Перенесено PLAN_CLOSE_3 к 30.12, USD | Перенесено остальных к 30.12, USD | Исходные открытые права, USD | Открытые права при 252 сессиях, USD |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for book in report["books"]:
        lines.append(f"| {book['model']} | {usd(book['terminal_withheld_plan_close_3_micro'])} | "
                     f"{usd(book['terminal_withheld_other_micro'])} | {usd(book['terminal_baseline_rights_micro'])} | "
                     f"{usd(book['terminal_full_delay_rights_micro'])} |")
    lines.extend([
        "",
        "В декабрьском событии MRK право у H и M имеет плановый срок 08.01.2021. Оно входит в исходные открытые "
        "права, поэтому дополнительный лаг не уменьшает кассу за 2020 год по этому событию. Июньское право MRK "
        "у B и октябрьские права T у трех книг учтены как условные поступления. Для трех событий исходное "
        "решение о денежном источнике остается STOP, а фактическое зачисление и разрешение расходовать деньги "
        "имеют статус UNKNOWN. Для их подтверждения нужна выписка исследуемого счета с суммой и датой "
        "зачисления и правило брокера о доступности этой суммы для покупки. Дата плана удостоверяет только "
        "принятое допущение о модельном платеже",
        "",
        f"На вымышленном источнике право на {usd(earned['earned_micro'])} USD начислено на {earned['quantity_before']} "
        f"акций {earned['date']}. После продажи остаток равен {held['quantity_before']}, а право сохраняет сумму "
        f"до модельного погашения {paid['date']}. У денежного счета без позиции на {zero['date']} право отсутствует. "
        f"На конце календаря остается отдельное право на {usd(open_last['remaining_micro'])} USD со сроком за горизонтом. "
        "Для E и C по исходным данным проверены только три даты входов без состояния по каждой из двух копий ленты, "
        "допуск к расчету NOT_GRANTED. Оценка относится к фиксированным пакетам периода разработки и не определяет "
        "результат стратегии при фактической задержке брокера",
        "",
    ])
    return "\n".join(lines)
