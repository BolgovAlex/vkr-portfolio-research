# Комплект ВКР R27

Отдельная версия после исследовательского повтора. В §6.6 и ответах комиссии добавлены условные VaR и ES разнесенной смеси отказов 2020 года. У исходного R26 четверть массы каждой ветки была без конечной оценки. В R27 восстановлены 40 дневных цен остатка HP и отдельно проверена модельная проводка дивиденда. При весе семейства 1/2 VaR и ES на уровнях 95% и 99% равны 11 364,34 USD у фиксированной смеси и 13 833,73 USD у ML с условной выплатой. Расчет относится к наблюдаемым ценам и заданным сценариям

Исходный R26, его книги, слайды, аннотации и демо сохранены. Фактическое время зачисления дивиденда, строгий допуск S01, независимый годовой рыночный тест и подача остаются открыты. В приложениях приведены дополнительные дневные цены DASH и датированные наблюдения расчетов S04

## Проверка после распаковки

```sh
python3.12 -B checks/r27_build/package.py verify
hp=checks/post_r27/research/s09_conditional_path_2020/hp_carry_sensitivity
python3.12 -B "$hp/verify.py" "$hp/checkpoints" \
  --parent checks/post_r26/research/s09_conditional_path_2020/annual_forecast_pair
python3.12 -B checks/post_r27/research/algorithm_growth/annual_market_marks/dash_alternate/audit.py --check

raw_nocp=$(mktemp -d)
unzip -q checks/post_r27/research/algorithm_growth/annual_market_marks/NOCP_DEC01_2026_SOURCE.zip -d "$raw_nocp"
(cd checks/post_r27 && python3.12 -B -m research.algorithm_growth.annual_market_marks.dec01_nocp \
  --previous "$raw_nocp/previous" --current "$raw_nocp/current" \
  --output research/algorithm_growth/annual_market_marks --check)
```

Для полной генерации распакованный `S09_2020_REPLAY_INPUTS_2026-12-02.zip` используется как рабочий корень. Перенесите в него `checks/post_r27/` с сохранением относительных путей, а из `checks/post_r26/` перенесите папку `research/s09_conditional_path_2020/annual_forecast_pair/` с объединением файлов. Обновление R27 включает три журнала исходных целевых решений. Команда из `CALCULATION.md` сверяет с ними каждый из 12 сигналов. Для демо используется тот же архив `M08_REPLAY_INPUTS_2026-12-02.zip`

## Условия продолжения исследования

| Участок | Вход для следующей приемки |
| --- | --- |
| S02, ранний состав | Датированные OHLCV по затронутым выпускам и полные 253 сессии признаков на двух ближайших сигналах. После получения повторить проверку ширины 200 |
| S04 и S09, деньги | Пары «дата сделки - дата расчета» по обыкновенным акциям на спорных неделях и отметки кастодиана о доступности денег и акций для портфельных книг |
| М05 и S08, рыночный год | Полный календарь до закрытия 04.01.2027, датированный состав, наблюдения аукционов и непрерывные денежные книги обеих политик |
| S01 и S10 | Общая поставка исполнения, дневных оценок и прав на резерве. Выбрать кандидата на разработке и закрепить протокол до открытия исходов |

## Повтор архива

Манифест закрепляет исходную ревизию, PDF, архив R26 и измененные файлы R27. Для печати используйте `checks/post_r27/research/submission/r25/render.cjs`, `VKR_EDITION=R27` и полный SHA исходной ревизии из манифеста в `VKR_SOURCE_REVISION`

```sh
snapshot=$(mktemp -d)
cp -R checks/post_r27/. "$snapshot/"
cp -R checks/r27_build/original/. "$snapshot/"
python3.12 -B checks/r27_build/package.py build \
  --base-zip /path/to/VKR_REVIEW_2026-12-02_R26.zip \
  --repo-root "$snapshot" \
  --pdf VKR.pdf \
  --output /path/to/VKR_REVIEW_2026-12-02_R27.zip
```
