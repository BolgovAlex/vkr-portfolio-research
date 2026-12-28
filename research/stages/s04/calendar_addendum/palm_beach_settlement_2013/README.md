# S04. Даты расчета в отчете фонда Palm Beach Gardens за IV квартал 2013 года

В отчете ICC Capital Management для Palm Beach Gardens Police Officers’ Retirement Fund проверены все строки раздела Purchases and Sales - Growth. На физической странице 17, напечатанной как страница 16, отдельно указаны Trade Date и Settle Date. Суммы 14 покупок и 10 продаж совпали до цента с итогами отчета: $1 300 342,06 и $736 931,88. [Отчет, стр. 17](https://www.resourcecenters.com/Pension%20Funds/Select%20Your%20Fund/Palm%20Beach%20Gardens%20Police%20Pension%20Fund/70Fund%20Performance/Archive/102013/Palm%20Beach%20Gardens%20Police%2012-31-2013%20Quarterly%20Performance%20Report.pdf#page=17) · [Построчная сверка](result.json) · [Квитанция загрузки](source.json)

Все 24 даты совпали с закрепленным календарем T+3. Если считать все сессии XNYS расчетными, совпали 22 даты. Две оставшиеся различают учет 14 октября 2013 года:

| Сделка | Trade Date | Settle Date в отчете и закрепленный T+3 | Только сессии XNYS |
| --- | --- | --- | --- |
| Покупка 1 600 Harley Davidson | 10.10.2013 | 16.10.2013 | 15.10.2013 |
| Продажа 400 McKesson HBOC | 09.10.2013 | 15.10.2013 | 14.10.2013 |

Это дополнительные данные одной пенсионной организации. Отчет не является платежной выпиской и не подтверждает время доступности денег на модельном счете. Прямое уведомление DTC/NSCC о режиме 14.10.2013 и полное закрытие S04 этой проверкой не установлены. [Предыдущие выписки](../trade_settlement_statements/README.md)

## Повтор

Исходный PDF размером 1 862 911 байт сохранен с SHA-256 `98a3a95992e3aac81ddb6f197bb45e0457c7132ffea5eb0737ad526a34248233`. Сценарий проверяет отпечаток PDF, единственную страницу раздела Growth, расположение шести колонок, число строк, суммы покупок и продаж и каждую расчетную дату. Для календаря требуется закрепленный `research/stages/s04/next/trade_dates.csv` с SHA-256 `a0eb6a4a46232248f6f8de2b0b38444ba2f48855eac643f4fd013238b40ec62a`. Путь к нему можно передать явно. Проверено на Python 3.12 и pdfplumber 0.11.9

```sh
python3.12 -B -m research.stages.s04.calendar_addendum.palm_beach_settlement_2013.audit \
  --raw /path/to/palm_beach_growth_2013.pdf \
  --calendar /path/to/trade_dates.csv --check
```
