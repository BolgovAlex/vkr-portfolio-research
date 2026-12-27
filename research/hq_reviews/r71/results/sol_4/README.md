# R71 Sol 4. Ценовые поля и округление годовых сценариев

Входы зафиксированы на
[ревизии выдачи](https://github.com/BolgovAlex/vkr-portfolio-research/tree/bd144384d1506ffce6287478e3f6e1db682e765a).
[Версии и SHA-256](output/inputs.json)

## Повтор из корня репозитория

~~~sh
r71_role=research/hq_reviews/r71/results/sol_4
r71_replay=$(mktemp -d)
python3.13 -I -B "$r71_role/run.py" . "$r71_replay/output"
diff -qr "$r71_role/output" "$r71_replay/output"
python3.13 -B -m unittest discover -s "$r71_role"
~~~

В ограниченном клоне по инструкции штаба добавьте к выданному списку
`/research/hq_reviews/r71/results/sol_4/`. Используется стандартная
библиотека CPython 3.13. Реальные входы ограничены выданными ключами,
календарем и опубликованной индексной шкалой

## Интерфейс и выходы

- [adapter.py](adapter.py) загружается по абсолютному пути. `process(request)`
  принимает один исходный скаляр цены и выдает целые центы и точное
  `shift_bp`. `null` в цене дает UNKNOWN, нулевая округленная цена
  дает STOP. Для `conditional_close` ответ подтверждает только арифметику.
  [Вымышленный запрос и ответ](output/example.json)
- [Карта 12 окон](output/coverage.csv), [пробелы](output/coverage_gaps.csv)
  и [совместные условные ключи](output/conditional_links.csv)
  проверяют роли и статусы marks, closes, execution и conditional
- [Сетка округления](output/rounding.csv) применяет 759 коэффициентов к
  восьми вымышленным ценам. Поля ошибки округления сравнивают точный
  целый результат с плавным. Поле `binary64_minus_exact_rounded_cents`
  сравнивает целые выходы двух реализаций. Ноль хранится в диагностике
  с STOP и без выходной цены. [Сводка](output/rounding_summary.csv)
- [Точные половины](output/edge_cases.csv) и
  [повторное применение шкалы](output/double_scaling.csv) иллюстрируют
  вымышленные граничные случаи. На первой сессии проверка лимита и
  переоценка используют одно преобразованное закрытие
- [Раздел ВКР](output/section.md) и [статусы](output/status.json).
  Точные дробные поля хранятся как числитель/знаменатель. Реальное
  исполнение UNKNOWN, торговая обработка STOP и годовой риск NOT_GRANTED
