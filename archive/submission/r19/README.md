# Воспроизводимый комплект ВКР R19

R19 продолжает R18 и предназначен для научной проверки. [Манифест](manifest.json) фиксирует ревизию, Git-отпечатки файлов и SHA-256 локальных входов. Доступ к [внешним снимкам](EXTERNAL.md) согласуется с владельцем

## Результаты

- S01 - в архиве Cboe BZX после снятия дублей 896 записей. На 19 из 49 границ есть остановки BZX, по тикеру CBOE на этих границах совпадений нет. Проверяется календарный интервал остановок. Строгий допуск остается 0 из 48. [Аудит Cboe](../../../research/completion/s01_cboe_bzx_halts/README.md)
- S02 - при пороге 200 выпусков ранний допуск вырос с 54 до 87 из 120 месяцев. Добавлены 885 проверенных пар «сигнал - выпуск». [Сверка Yahoo](../../../research/stages/s02/extension_1990/yahoo_historical_symbols/README.md)
- S03 - выпуск Yahoo добавил на ранее пустых ключах 640 ATR, 284 моментума за 252 сессии, 197 оценок диапазона и 281 значение относительного объема. Покрытие считается на 60 000 ранних парах. [Выпуск Yahoo](../../../research/stages/s03/market_features/yahoo_historical/README.md) · [Предыдущий выпуск Kibot и Yahoo](../../../research/stages/s03/market_features/verified_early/README.md)
- S09 - добавлены 53 оценки HSIC, из них 52 условны в модели единой архивной шкалы. Пропуски оценок возможных удержаний сократились с 72 до 19. Оценка нового выпуска APA за 23.03.2021 закрыла еще один пропуск. Осталось 18 пропусков оценок и 668 пропусков торгового статуса выхода. Полных годовых окон 0 из 46. [Расчет HSIC](../../../research/algorithm_growth/round6/hsic_nominal_scale/README.md) · [Расчет APA](../../../research/algorithm_growth/round6/apa_march_mark/README.md)

## Проверка распаковки

Из корня распакованного архива с Python 3.12. Папка окружения располагается вне распаковки. Для повтора S09 без сети после установки зависимостей подключите отдельно сохраненный снимок события HSIC

```sh
python3.12 -m venv /path/to/r19-env
/path/to/r19-env/bin/python -m pip install -r checks/r17_build/requirements.txt
/path/to/r19-env/bin/python -B checks/r19_build/package.py verify --replay-s09 \
  --frozen-inputs /path/to/r19-frozen-inputs
```

Команда `verify` сверяет контрольные суммы файлов, Git-отпечатки исходников и локальные ссылки. Параметр `--replay-s09` запускает расчеты HSIC и APA и сравнивает отчеты и оценки. [Состав внешних входов и повторы Cboe, S02 и S03](EXTERNAL.md)

## Сборка

Укажите зафиксированный R18 и снимок репозитория на ревизии из манифеста. Сборка сверяет R18 и исходники по закрепленным отпечаткам

```sh
python3.12 -B research/submission/r19/package.py build \
  --base-zip /path/to/VKR_REVIEW_2026-11-29_R18.zip \
  --repo-root /path/to/source-snapshot \
  --output /path/to/VKR_REVIEW_2026-11-29_R19.zip
```
