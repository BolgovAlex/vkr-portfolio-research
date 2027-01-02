"""Учебный портфель TEST и разрешенные сводки США"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research" / "hq_reviews"))


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["recovery"]:
        try:
            from r219.acceptance.app import main as recovery
        except ModuleNotFoundError:
            print("Для сравнения сроков восстановления нужен комплект R219", file=sys.stderr)
            return 2
        return recovery(args[1:])
    if args[:1] == ["balanced"]:
        try:
            from r218.acceptance.app import main as balanced
        except ModuleNotFoundError:
            print("Для оценки риска по всем окнам нужен комплект R218", file=sys.stderr)
            return 2
        return balanced(args[1:])
    if args[:1] == ["years"]:
        try:
            from r217.acceptance.app import main as years
        except ModuleNotFoundError:
            print("Для сравнения календарей нужен комплект R217", file=sys.stderr)
            return 2
        return years(args[1:])
    if args[:1] == ["closing"]:
        try:
            from r216.acceptance.app import main as closing
        except ModuleNotFoundError:
            print("Для переоценки акций нужен комплект R216", file=sys.stderr)
            return 2
        return closing(args[1:])
    if args[:1] == ["us"] and any(arg.split("=")[0] == "--report" for arg in args[1:]):
        try:
            from r220.acceptance.app import main as report_us
        except ModuleNotFoundError:
            print("Для сводного отчета нужен комплект R220", file=sys.stderr)
            return 2
        return report_us(args[1:])
    if args[:1] == ["us"]:
        try:
            from r215.acceptance.app import main as us
        except ModuleNotFoundError:
            print("Для сравнения портфелей США нужен комплект R215", file=sys.stderr)
            return 2
        return us(args[1:])
    if args[:1] == ["forecast"]:
        try:
            from r214.acceptance.app import main as forecast
        except ModuleNotFoundError:
            print("Для сравнения прогнозов нужен комплект R214", file=sys.stderr)
            return 2
        return forecast(args[1:])
    if args[:1] == ["exit"]:
        try:
            from r213.acceptance.app import main as liquidate
        except ModuleNotFoundError:
            print("Для оценки продажи портфеля нужен комплект R213", file=sys.stderr)
            return 2
        return liquidate(args[1:])
    if args[:1] == ["fees"]:
        try:
            from r212.acceptance.app import main as fees
        except ModuleNotFoundError:
            print("Для сравнения комиссий нужен комплект R212", file=sys.stderr)
            return 2
        return fees(args[1:])
    if args[:1] == ["attribution"]:
        try:
            from r211.acceptance.app import main as attribution
        except ModuleNotFoundError:
            print("Для разложения капитала нужен комплект R211", file=sys.stderr)
            return 2
        return attribution(args[1:])
    if args[:1] == ["statement"]:
        try:
            from r210.acceptance.app import main as statement
        except ModuleNotFoundError:
            print("Для ведомости исполнения нужен комплект R210", file=sys.stderr)
            return 2
        return statement(args[1:])
    if args[:1] == ["slippage"]:
        try:
            from r209.acceptance.app import main as slippage
        except ModuleNotFoundError:
            print("Для расчета проскальзывания нужен комплект R209", file=sys.stderr)
            return 2
        return slippage(args[1:])
    if args[:1] == ["explain"]:
        try:
            from r208.acceptance.app import main as explain
        except ModuleNotFoundError:
            print("Для разбора годового счета нужен комплект R208", file=sys.stderr)
            return 2
        return explain(args[1:])
    if args[:1] == ["depth"]:
        try:
            from r207.acceptance.app import main as depth
        except ModuleNotFoundError:
            print("Для оценки глубины нужен комплект R207", file=sys.stderr)
            return 2
        return depth(args[1:])
    if args[:1] == ["allocate"]:
        try:
            from r206.acceptance.app import main as allocate
        except ModuleNotFoundError:
            print("Для сравнения лимитов нужен комплект R206", file=sys.stderr)
            return 2
        return allocate(args[1:])
    if args[:1] == ["budget"]:
        try:
            from r205.acceptance.app import main as budget
        except ModuleNotFoundError:
            print("Для расчета цен нужен комплект R205", file=sys.stderr)
            return 2
        return budget(args[1:])
    if args[:1] == ["audit"]:
        try:
            from r204.acceptance.app import main as audit
        except ModuleNotFoundError:
            print("Для разбора TEST нужен комплект R204", file=sys.stderr)
            return 2
        return audit(args[1:])
    if args[:1] == ["execution"]:
        try:
            from r203.acceptance.app import main as execution
        except ModuleNotFoundError:
            print("Нужен комплект анализа исполнения из R203", file=sys.stderr)
            return 2
        return execution(args[1:])
    if not args or args in (["-h"], ["--help"]):
        print("""Управление учебным портфелем и разбор сохраненных решений США

История США и анализ исполнения
  vkr.py us --report usa.html             Итоговый отчет США с выбором пары и срока
  vkr.py recovery --pair H-M --months 12   Время восстановления после падения
  vkr.py balanced --pair B-M              Риск при равном весе годовых окон
  vkr.py years --pair H-M                 Рост и риск по непересекающимся годам
  vkr.py closing --stress 5               Как цены меняют порядок трех счетов
  vkr.py us --pair B-M [--flat]           Четыре портфеля США, разность и риск
  vkr.py forecast --boost 40              Доля бустинга и границы ошибки прогноза
  vkr.py exit H-M --bp 10 --slip 0        Касса и выручка при полной продаже портфеля
  vkr.py fees H-M --bp 10                 Рост, капитал и лимиты при комиссии на сторону
  vkr.py attribution B-H --year 2013      Вклад бумаг, доли акций и комиссии
  vkr.py statement report.html            Ведомость исполнения и запаса денежных средств
  vkr.py slippage B-H --bp 10             Цена сделки, разница капитала и касса
  vkr.py explain B-H                      Вклад бумаг, сделок и прав в результат
  vkr.py explain B --date 2020-05-01      Ведомость на закрытие сессии
  vkr.py depth AMZN-36000-BUY USD10000 --arrival   Сумма, касса и стакан
  vkr.py allocate H 2020-11-30             Равные суммы и общий процент
  vkr.py budget B 2020-06-30 --bp 100      Допустимые цены и риск пакета
  vkr.py budget B 2020-06-30 --nav25       Предел заявки для бюджета счета
  vkr.py audit my-demo/first               Закрытый шаг TEST и недобор до цели
  vkr.py audit --example B/guard_half      Пример с известной очередью
  vkr.py execution B 2020-04-30            Решение на сигнале
  vkr.py execution B 2020-04-30 --report   Деньги и отклонение от цели
  vkr.py history --pair B-H --years 5      Сохраненное сравнение на долях

Учебный счет TEST
  vkr.py demo my-demo --model B            Пример в новой папке
  vkr.py show my-demo/second               Продолжение после закрытия
  plan, template, sales, buys, close       Управление по шагам
  trades, repair, buffer                   Вклад операций и проверка лимитов

Для параметров отдельной команды добавьте --help. Подключения к брокеру нет""")
        return 0
    try:
        from r200.acceptance.app import main as portfolio
    except ModuleNotFoundError:
        print("Для управления учебным портфелем нужен комплект R200", file=sys.stderr)
        return 2
    return portfolio(args)


if __name__ == "__main__":
    sys.exit(main())
