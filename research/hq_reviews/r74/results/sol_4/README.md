# R74 Sol 4. Происхождение сценарной цены

Статическая работа по
[ревизии выдачи](https://github.com/BolgovAlex/vkr-portfolio-research/tree/8666133aded17469ccb5cfc4042db693983c1108).
[Версии и SHA-256 входов](output/inputs.json)

## Повтор из корня репозитория

~~~sh
r74_role=research/hq_reviews/r74/results/sol_4
r74_replay=$(mktemp -d)
python3.13 -I -B "$r74_role/run.py" . "$r74_replay/output"
diff -qr "$r74_role/output" "$r74_replay/output"
python3.13 -B -m unittest discover -s "$r74_role"
~~~

В ограниченном клоне по инструкции штаба добавьте к списку
`/research/hq_reviews/r74/results/sol_4/`. Используется стандартная
библиотека CPython 3.13

## Интерфейс и артефакты

- [adapter.py](adapter.py) загружается по абсолютному пути. `process(request)`
  принимает проекцию одной фазы и уже проверенный исходный номинал.
  Известный номинал должен совпадать с source_cents, а поле режима -
  с точным однократным пересчетом. Ответ `quote_usd` в двухзнаковом
  представлении существует отдельно от исходного ряда.
  [Вымышленный запрос и ответ](output/example.json)
- [Вымышленные проверки R59](output/synthetic_source_checks.csv)
  используют только подготовку отметки и проверку исходной пары цен.
  Сохранены отпечатки входа до и после приема. При конфликте в исходной
  паре до project дело не доходит
- [Карта фаз](output/coverage.csv) и [физические префиксы](output/projection_prefixes.csv)
  сверяют датированные строки на всех 253 датах. Оцениваются только
  готовые проекции и признаки доступности. [Пропуски](output/projection_unknown.csv)
  и [условные исключения](output/conditional_exclusion.csv) сохранены
  по ключам. Условное предложение не передается через project
- [Границы ошибок передачи](output/price_errors.csv) и [примеры](output/price_error_examples.csv)
  используют знаменатель в виде корректной однократно измененной цены
  в центах. Доли совпадений рассчитаны от известных строк той же фазы
  и режима. Дробные поля точные
- [Раздел ВКР](output/section.md) и [статусы](output/status.json).
  Рыночное исполнение UNKNOWN. Применение цен к состоянию счета и
  операции STOP, все места расписания NOT_GRANTED
