"""Денежные и годовые запасы без изменения условного пакета"""

CASH_FIELDS = ("free", "due", "past", "current", "fixed")


def scored(row, arm, d, n=None):
    """Добавить неверно зафиксированный новый порог к общим запасам"""
    from r151 import feed

    target = row["plans"][arm]["n"] if n is None else n
    margins = feed.scores(row, target, d, short=True)
    # Старые сроки и ошибочный новый порог используют один нижний сценарий
    return dict(**margins, fixed=margins["past"] + row["past"] - feed.KEEP)


def cash(row, arm, d, n=None):
    """Вернуть кассу и запасы трех сроков вместе с диагностикой fixed"""
    margins = scored(row, arm, d, n)
    return {key: margins[key] for key in CASH_FIELDS}
