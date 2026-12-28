# Комплект ВКР R26

2 декабря 2026 года

В корне комплекта находятся PDF, исходный текст рукописи, две аннотации в `formal`, слайды, ответы для защиты, демо М08 и проверенные приложения. Исходная ревизия научных материалов - `feff2b4b01e122d1c1931a2dc823ca5e6cdfde45`. [Выпуск в Git](https://github.com/BolgovAlex/vkr-portfolio-research/tree/feff2b4b01e122d1c1931a2dc823ca5e6cdfde45)

- §6.5 и слайд 7 связывают точные границы годового риска с доступной информацией и соседством отказов. Расчет на трех календарях и отдельный перебор сохранены в `checks/annual_joint_caps/information_series`
- §6.6 сверяет условный счет равных весов и годовую пару прогнозов на календаре 2020 года. У исходной пары 6 полных счетов на 252 переходах. Чувствительность к отказам сохраняет 24 полных и 6 незавершенных книг, включая неизвестную массу разнесенной смеси
- В режиме демо М08 можно проверить горизонты 252, 756 и 1260 сессий, отмену и неполные данные. Экран оценивает риск удержания после одного сигнала. Адаптивный годовой риск рассчитывается отдельно
- Строгий допуск S01 составляет 0 из 48. Независимый годовой рыночный тест и итоговое сравнение S10 открыты. Карточка темы, согласование аннотаций, подача, отзыв и защита проверяются отдельно по календарю программы

## Проверка после распаковки

Команды выполняются из корня комплекта. В проверке PDF используется pypdf. Проверка книг М04 использует сохраненные заявки, сделки и расчеты, а точный перебор М05 использует сохраненные номинальные книги

```sh
python3.12 -B checks/r26_build/package.py verify
python3.12 -B checks/annual_joint_caps/information_series/study.py --check
python3.12 -B checks/annual_joint_caps/information_series/verify_independent.py --check

annual=checks/post_r26/research/s09_conditional_path_2020/annual_forecast_pair
python3.12 -B "$annual/verify.py" --summary "$annual/primary_summary.json"
python3.12 -B "$annual/verify.py" --summary "$annual/sensitivity_summary.json"
```

## Внешние входы

Архив `S09_2020_REPLAY_INPUTS_2026-12-02.zip` содержит точные входы условных прогонов 2020. Архив `M08_REPLAY_INPUTS_2026-12-02.zip` содержит подготовленную папку демо и входы четырех дат выпуска. У обоих есть опись `REPLAY_SHA256SUMS`. Контрольные суммы самих архивов указаны в манифесте комплекта

```sh
python3.12 -B checks/r26_build/package.py verify --replay-inputs-dir /path/to/inputs
```

Следующие команды выполняются из распакованного архива S09. Для равных весов использовался Python 3.12.14 и pandas 2.3.3, для годовой пары - Python 3.13.2 и pandas 2.3.3. В чистом повторе годовой пары на pandas 2.2.3 совпали финансовые исходы, сценарные веса, сертификаты и причинные проверки. Отличались записи о версии библиотеки и времени расчета

```sh
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python3.12 -B -m tools.s09.conditional_2020_equal_control --check
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python3.13 -B -m tools.s09.m04_kelly_pair --check
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python3.13 -B -m tools.s09.m04_annual_pair_2020 --output /path/to/clean/annual
```

Из распакованного архива М08 команда `python3.12 -B verify_replay.py` сверяет пять отчетов, а `python3.12 -B research/completion/m08/app/server.py` открывает демо. Обе поставки проверены локально. Правила доступа к другим рыночным выгрузкам сохранены в `EXTERNAL_INPUTS.md`. Требования программы и шаблон титульного листа находятся в `formal`

## Повтор PDF и архива

Рендер использует Chrome, Node, markdown-it, KaTeX и Playwright. Путь к Chrome при необходимости задается через `VKR_CHROME`. Сборка использует проверенный PDF, закрепленный в манифесте. Новая печать в другой момент меняет метаданные PDF

```sh
VKR_SOURCE_REVISION=feff2b4b01e122d1c1931a2dc823ca5e6cdfde45 \
  node checks/post_r26/research/submission/r25/render.cjs M09_MANUSCRIPT.md /path/to/fresh/VKR.pdf

snapshot=$(mktemp -d)
cp -R checks/post_r26/. "$snapshot/"
cp -R checks/r26_build/original/. "$snapshot/"
python3.12 -B checks/r26_build/package.py build \
  --base-zip /path/to/VKR_REVIEW_2026-12-02_R25.zip \
  --repo-root "$snapshot" \
  --pdf VKR.pdf \
  --output /path/to/VKR_REVIEW_2026-12-02_R26.zip
```
