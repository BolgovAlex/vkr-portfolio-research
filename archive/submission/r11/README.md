# Воспроизводимый комплект ВКР R11

[Приложение к ВКР](../M09_APPENDIX_R11.md) · [Ответы к защите](../../../thesis/defense/DEFENSE_QA.md) · [Ревизия расчетов](https://github.com/BolgovAlex/vkr-portfolio-research/tree/82f17006e04218cf0e26fdbe16417aba9b293fcb)

В R11 сохранены результаты и тесты R10. Добавлены приложение, один ответ к защите и расчетный слой по новой ревизии. Унаследованные программы проверки запускаются из того же места и сверяют единый манифест распаковки

| Этап | Проверка из комплекта |
| --- | --- |
| М05 | Независимый пересчет VaR, ES и интервалов на 59 и 299 путях с блоками по 21 и 63 сессии. Повтор общего теста всех 20 условий из включенных путей. Одна потеря равного взвешивания превысила строгий лимит, p = 0,19915. [Постановка и результат](../../../research/completion/m05_policy_year_scale/JOINT_LIMITS.md) |
| S02 | Сверка квитанции восстановления закрытий General Mills по двум 253-сессионным окнам и чисел по границе торгов. [Расчет](../../../research/stages/s02/extension_1990/yahoo_nominal_probe.md) |
| S03 | Сверка успешной выдачи полного текста до отсечки для 103 подач и запросов без кода ответа для двух подач по общей таблице времени доступности. [Проверка](../../../research/stages/s03/sec_quarter_audit/public_edgar_logs/README.md) |
| S04 | Сверка восьми аукционных сделок Arca и семи доступных пар «аукционная цена — дневная отметка Nasdaq». [Проверка](../../../research/algorithm_growth/auction_arca_development/README.md) |

## Запуск из папки распаковки

Нужен Python 3.12. Для автономного повтора М05 проверены NumPy 2.3.5 и pandas 2.2.3. Виртуальную среду и новые файлы вывода создавайте за пределами распаковки. Манифест охватывает весь комплект

```sh
python3.12 -m venv /path/to/r11-environment
/path/to/r11-environment/bin/python -m pip install numpy==2.3.5 pandas==2.2.3
/path/to/r11-environment/bin/python -B checks/r11_build/verify.py
```

Для отдельного запуска прежних проверок из корня распаковки используйте `python3.12 -B checks/r10_build/verify.py`. Совместная проверка R11 запускает этот сценарий первой

R11 пересчитывает итог М05 из сохраненных путей разработки. Исходный запуск рыночного движка, допуск S01, итоги S10 и независимый год требуют отдельных входов. Строгий допуск резерва остается 0 из 48. Эти материалы предназначены для проверки и защиты ВКР

## Внешние входы

**S03.** Два ZIP SEC с датами 25.02.2011 и 31.07.2020 перечислены в [описании источников](../../../research/stages/s03/sec_quarter_audit/public_edgar_logs/README.md). Передайте их общую папку из корня распаковки. При наличии обоих исходников запускается полный пересчет сохраненной квитанции SEC

```sh
python3.12 -B checks/r11_build/verify.py --edgar-logs /path/to/sec-logs
```

**S02.** Для восстановления GIS нужны шесть сохраненных ответов Yahoo chart, ранние входы котировок и состава, снимок Johnbrick от 28.11.2026 и мартовский Parquet. Имена и отпечатки заданы в программе, ссылки есть в [пояснении](../../../research/stages/s02/extension_1990/yahoo_nominal_probe.md). Для этого запуска проверены exchange_calendars 4.13.3, PyArrow 22.0.0, pandas 2.3.3 и NumPy 2.5.5. Используйте отдельную среду, если версии для М05 уже установлены

```sh
cd checks/post_r11
python3.12 -B -m tools.repro.s02_yahoo_nominal_probe \
  --vendor /path/to/yahoo --inputs /path/to/s02-inputs \
  --johnbrick-new /path/to/johnbrick-2026-11-28.parquet \
  --march-minutes /path/to/ohlcv_1995-03.parquet > /tmp/r11-gis.json
cmp /tmp/r11-gis.json research/s02_extension_1990/yahoo_nominal_probe.json
```

**S04.** Нужны образец канала Arca, дневная сводка CTA и сохраненные ответы Nasdaq на 04.01.2021. URL и контрольные суммы приведены в [квитанции площадок](../../../research/algorithm_growth/auction_arca_development/README.md). Выполните команду из корня распаковки

```sh
arca_check=checks/post_r11/research/algorithm_growth/auction_arca_development
python3.12 -B "$arca_check/verify_venue_scope.py" \
  --arca /path/to/arca.gz --cta /path/to/cta.csv \
  --charts /path/to/nasdaq-chart-responses > /tmp/r11-arca.json
cmp /tmp/r11-arca.json "$arca_check/venue_scope.json"
```

## Сборка

Нужен точный R10 и снимок репозитория с источниками [ревизии расчетов](https://github.com/BolgovAlex/vkr-portfolio-research/tree/82f17006e04218cf0e26fdbe16417aba9b293fcb), сборкой R11 и двумя согласованными текстами для выпуска. Полный список файлов и отпечатки приведены в [манифесте](manifest.json). Версии Python и zlib влияют на бинарный вид ZIP

```sh
python3.12 -B research/submission/r11/build.py \
  --base-zip /path/to/VKR_REVIEW_2026-11-29_R10.zip \
  --repo-root /path/to/source-snapshot \
  --output /path/to/VKR_REVIEW_2026-11-29_R11.zip
```
