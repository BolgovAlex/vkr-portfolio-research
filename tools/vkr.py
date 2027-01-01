"""Учебный портфель TEST и разрешенные сводки США"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research" / "hq_reviews"))


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["execution"]:
        try:
            from r203.acceptance.app import main as execution
        except ModuleNotFoundError:
            print("Нужен комплект анализа исполнения из R203", file=sys.stderr)
            return 2
        return execution(args[1:])
    if not args or args in (["-h"], ["--help"]):
        print("""Управление учебным портфелем и разбор сохраненных решений США

Анализ исполнения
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
