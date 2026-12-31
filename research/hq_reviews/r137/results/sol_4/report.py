"""Раздел ВКР и вымышленный пример из агрегатов"""

MODES = {"delayed": "Выручка задержана", "available": "Выручка доступна"}
BINDING = {
    "active_cash_binding": "касса", "active_total_weight_binding": "общая доля акций",
    "active_issue_weight_binding": "лимит выпуска", "active_binding_ties": "совпадение ограничений",
    "active_no_binding_below_cap": "предел проверки 100%",
}


def decimal(number, digits=2):
    if number is None:
        return "UNKNOWN"
    return f"{number:,.{digits}f}".replace(",", " ").replace(".", ",")


def table(headers, rows):
    def line(values):
        return "| " + " | ".join(map(str, values)) + " |"

    return "\n".join((line(headers), line(["---"] * len(headers)), *(line(row) for row in rows)))


def result_table(rows):
    return table(
        ("Выручка", "Метод", "Допущенные со сделками", "Касса связывает", "80% связывает", "10% связывает",
         "Равные пределы", "Запас при 10 б.п.", "Средний порог кассы, б.п.", "Средний общий порог, б.п."),
        ([MODES[r["mode"]], r["method"], r["ready_traded_signals"], r["active_cash_binding"],
          r["active_total_weight_binding"], r["active_issue_weight_binding"], r["active_binding_ties"],
          r["active_headroom_above_design_tolerance"], published_mean(r["mean_cash_limit_bp_of_price"]),
          published_mean(r["mean_joint_limit_bp_of_price"])] for r in rows),
    )


def published_mean(value):
    return "скрыто" if value is None else decimal(value)


def order_table(rows):
    fields = ("before_usd", "target_usd", "buy_usd", "linked_sale_usd", "forced_sale_usd")
    return table(
        ("Строка", "Было в акциях", "Цель", "Купить", "Продать связанную позицию", "Обязательная продажа"),
        ([item["line"], *(decimal(item[k]) for k in fields)] for item in rows),
    )


def leading_constraint(row):
    highest = max(row[key] for key in BINDING)
    if not highest:
        return "UNKNOWN", 0
    return ", ".join(label for key, label in BINDING.items() if row[key] == highest), highest


def section(summary):
    scope, test = summary["scope"], summary["checks"]
    main = [row for row in summary["strict"] if row["target"] == "robust"]
    delayed = next(row for row in main if (row["mode"], row["method"]) == ("delayed", "retain"))
    available = next(row for row in main if (row["mode"], row["method"]) == ("available", "retain"))
    radial = next(row for row in main if (row["mode"], row["method"]) == ("delayed", "radial"))
    matched = next(row for row in main if (row["mode"], row["method"]) == ("delayed", "matched"))
    dominant, n = leading_constraint(delayed)
    second, m = leading_constraint(available)
    illustrative = summary["example"]
    late = next(row for row in summary["late_counts"] if (row["target"], row["mode"], row["method"])
                == ("robust", "delayed", "retain"))
    d_limit = illustrative["limits"]["delayed"]["joint_limit"]
    a_limit = illustrative["limits"]["available"]["joint_limit"]
    note = "\n\nПри остановке доступная часть и причина указаны в [сводке](summary.json)" if summary["stops"] else ""
    return f"""# Приказы и предел неблагоприятной цены

Проверены {scope['strict_signals']} строгих сигналов из {scope['signals']}, с тремя методами, пятью исходными целями и двумя режимами выручки на каждом сигнале. Для исходной цели robust и метода retain при задержке выручки запас сверх заложенных 10 б.п. есть в {delayed['active_headroom_above_design_tolerance']} из {delayed['ready_traded_signals']} допущенных месяцев со сделками. При доступной выручке запас есть в {available['active_headroom_above_design_tolerance']} из {available['ready_traded_signals']} таких месяцев. Пакеты в каждом режиме заново берутся из подготовленных решений на прежнем состоянии H

## Приказы по исходным отметкам

Для выпуска $i$ покупка равна $b_i=(v_i-c_i)_+$, связанная продажа равна $d_i=(c_i-v_i)_+$. Суммарная покупка $B=\\sum b_i$, суммарная продажа $S=e+\\sum d_i$. Вход $e$ передается отдельным обязательным выходом, сведений об отдельных выпусках в нем нет. Суммы задаются долями начального счета. Количество акций требует номинальной цены и правил лота и здесь остается UNKNOWN

## Порог цены

При комиссии $t=0,001$ покупки дорожают на долю $s$, продажи дешевеют на ту же долю. Комиссия применяется к изменившемуся номиналу. Обозначим $F=\\sum v_i$, $A_0=1-t(B+S)$ и $L=(1+t)B+(1-t)S$. Тогда капитал при неизменных отметках равен $A(s)=A_0-Ls$

- При доступной выручке запас кассы равен $A_0-F$, скорость его уменьшения равна $L$
- При задержке запас равен $C-(1+t)B$, скорость равна $(1+t)B$, где $C$ - прежняя свободная касса. Продажи по-прежнему уменьшают капитал через издержки и влияют на лимиты веса
- Для общей доли акций запас равен $0,8 A_0-F$, скорость равна $0,8L$. Для выпуска $i$ запас равен $0,1 A_0-v_i$, скорость равна $0,1L$

Каждый порог равен запасу, деленному на скорость уменьшения, с ограничением сверху единицей. Статическая допустимая касса без покупок при задержке и любые другие ограничения с нулевой скоростью не связывают цену. Совместная граница равна минимуму. При точном равенстве допустимость включительна. Малый отрицательный запас в исходных отметках в пределах 1e-10 учитывается как ноль. При заданном сдвиге нехватка в пределах 1e-10 учитывается отдельно от точного прохождения

Гарантия распространяется и на разные смещения отдельных исполнений, если каждое неблагоприятное смещение не превышает совместной границы. Дополнительный расход покупок равен $(1+t)\\sum b_i s_i$, дополнительный расход продаж равен $(1-t)\\sum d_i u_i$ с тем же учетом обязательного выхода. Коэффициенты неотрицательны, поэтому наихудший допустимый случай получается при равном сдвиге всех исполнений до границы. Это гарантия для полных исполнений в выбранном режиме выручки и при прежних отметках

## Строгий участок, исходная цель robust

{result_table(main)}

Связывающие условия и запас посчитаны на допущенных датах со сделками. Ограничения, равные с денежной точностью 1e-10, выделены в отдельный столбец. Средние пороги выражены в б.п. цены с верхней границей 10 000 б.п. и тем же знаменателем. Среднее скрыто при малой открытой поддержке. Для retain наиболее частый результат при задержке - {dominant} на {n} датах. При доступной выручке наиболее частый результат - {second} на {m} датах

При задержанной выручке и той же стоимости акций $F$ у radial касса связывает порог в {radial['active_cash_binding']} месяцах, а у matched лимит выпуска связывает в {matched['active_issue_weight_binding']}. Запас сверх 10 б.п. есть в {radial['active_headroom_above_design_tolerance']} месяцах у radial и в {matched['active_headroom_above_design_tolerance']} у matched. При переходе от radial к retain средняя связанная продажа сокращается с {decimal(radial['mean_linked_sales_pct_of_capital'])}% до {decimal(delayed['mean_linked_sales_pct_of_capital'])}% входящего капитала. Знаменатель этого среднего - все {scope['strict_signals']} строгих сигналов

Из {test['strict_direct_package_checks']} пакетов строгого окна численный запас при 10 б.п. получился отрицательным в {test['strict_design_tolerance_only']} случаях, в пределах допуска с учетом машинной погрешности. В {test['strict_roundoff_sign_disagreements']} проверках знак у нуля меняется при прямом сложении сумм покупки, продажи и комиссии. Поэтому точный знак вычисленного остатка и прохождение с численным допуском представлены раздельно. [Пять целей](limits.csv)

## Вымышленный пример для приложения

Счет равен {decimal(illustrative['capital_usd'], 0)} USD. Все суммы в таблице выражены в USD по отметкам

{order_table(illustrative['orders'])}

Покупка по отметке составляет {decimal(illustrative['buy_mark_usd'])} USD, продажа {decimal(illustrative['sale_mark_usd'])} USD. При сдвиге 10 б.п. и комиссии 10 б.п. покупка стоит {decimal(illustrative['buy_paid_usd'], 3)} USD. Из прежней кассы {decimal(illustrative['cash_before_usd'])} USD остается {decimal(illustrative['free_before_proceeds_usd'], 3)} USD. Чистая выручка при этом равна {decimal(illustrative['sale_net_usd'])} USD. В режиме задержки она еще не оплачивает покупку. Совместная граница этого же пакета равна {decimal(10_000 * d_limit, 3)} б.п. при задержке и {decimal(10_000 * a_limit, 3)} б.п. при доступной выручке. [Таблица примера](example.csv)

## Граница вывода

Для позднего окна показаны только счетчики. В главной комбинации robust, delayed, retain это {late['signals']} сигналов, из них {late['ready_traded_signals']} допущенных сигналов со сделками. [Поздние счетчики](late_counts.csv)

Расчет отвечает за условные деньги и веса внутри отдельного пакета. Рыночное исполнение, фактический момент получения выручки и перенос вывода на независимое окно остаются UNKNOWN. Новый торговый расчет STOP{note}
"""
