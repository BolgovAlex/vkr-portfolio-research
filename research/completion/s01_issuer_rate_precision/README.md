# S01. Точность ставок и дат в таблицах эмитентов

По официальным таблицам Cardinal Health, Dominion Energy и Kinder Morgan сверено по 16 денежных выплат. Сумма на акцию, дата фиксации и назначенная дата выплаты совпали с базовым слоем все 48 раз. Значения архива Yahoo во всех случаях совпали с округлением ставки эмитента до трех десятичных знаков, у половины шага с округлением вверх. Максимальная разница составила $0,0005 на акцию. Сверка относится к выбранным трем выпускам. [Результат по строкам](comparison.csv) · [Cardinal Health](https://ir.cardinalhealth.com/stock-info/dividend-history/default.aspx?LanguageId=1) · [Dominion Energy](https://investors.dominionenergy.com/stock-information/dividends-and-splits/default.aspx?LanguageId=1) · [Kinder Morgan](https://ir.kindermorgan.com/stock-information/dividend-history/default.aspx?os=av)

У Cardinal Health пять дат ex-dividend в таблице компании приходятся на дни без сессии NYSE и расходятся с базой. При сверке по установленной дате фиксации базовый ex-date во всех пяти случаях совпадает с датой обычных расчетов. Два события приходятся на границы окон S01, 02.10.2023 и 01.07.2024. Обе версии сохранены. Биржевая дата по этому сравнению остается условием для проверки права. [Даты и ставки из таблиц эмитентов](issuer_terms.csv) · [Сводка](evidence.json)

Условия выплаты и календарный вывод относятся к праву, а поступление по счету подтверждается отдельной проводкой. Строгий допуск остается 0 из 48. Исходы стратегий не открывались. [Строгий реестр М06](../m06_reserved_release_review/by_month.csv)

```bash
python -B -m research.completion.s01_issuer_rate_precision.audit --check
```
