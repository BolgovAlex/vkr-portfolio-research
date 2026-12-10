# Повтор из чистой копии main

Из файлов ревизии e887eba повторены **21 расчет**. Дополнительно прошли **15 тестов** весов и денежного учета. При удалении одной внешней страницы проверка М04 остановилась на отсутствующем файле. После восстановления расчет повторяется с точными входными байтами. [Ревизия](https://github.com/BolgovAlex/vkr-portfolio-research/commit/e887ebafcc3ae2908404eaffe070b7d59062b754), [квитанция](result.json)

Для запуска из клона используются два источника. В публичном архиве v1 найдены все 11 страниц дивидендов, использованных в локальном повторе. SHA-256 каждого файла совпал. Еще один повтор 21 команды из чистой копии прошел с этими публичными архивами. Оригинальный архив 52 отчетов Nasdaq сохранен в Git; содержимое и хеши соответствуют старому манифесту. Архив 12 предсигнальных отчетов уже лежит в пакете проверки объема. [Скачать raw v1](https://github.com/BolgovAlex/vkr-portfolio-research/releases/download/data-release-v1-2026-11-17/data_release_v1_raw_20261117.zip), [архив 52 отчетов](../../algorithm_growth/round6/nasdaq_exit_volume/VKR_S09_NASDAQ_CROSSSTATS_52_SOURCES_2026-11-29.zip), [манифест Nasdaq](../../algorithm_growth/round6/nasdaq_exit_volume/sources.json)

Рабочая среда для этих команд - Python 3.13.16. Укажите путь к скачанному архиву v1. Скрипт восстанавливает только отсутствующие 11 входов и отказывается от перезаписи файла с другими байтами. Обучение ML и пересборку рангов отдельно повторяют в зафиксированном окружении Python 3.12.16. [Версии среды и другие команды](../REPRODUCE.md)

```sh
python -B -m research.mop_dynamic_policy.reproduce_main_20261210.run --dividends /path/to/data_release_v1_raw_20261117.zip
```

## Дополнительный повтор после обновления main

Из архива ревизии cbf79eb с теми же 11 восстановленными публичными входами прошли еще семь команд. Все завершились с кодом 0. Сохранились контрольные остановки парной ленты 2019 на 167 закрытиях и сравнения прогноза и весов на 252, 252 и 41 закрытии. [Ревизия](https://github.com/BolgovAlex/vkr-portfolio-research/commit/cbf79ebb56ceaa74470c92b4a04a8e417a5b1531)

| Пакет | Команды |
| --- | --- |
| [Веса 2019](../reachable_guard_blend_equal_control_2019/README.md) | `--check`, `--check-stops` |
| [Порядок аукционных ограничений](../auction_cap_order_2021/README.md) | `--check` |
| [Счет на 1 млн USD](../auction_capacity_scale_2021/README.md) | `--check` |
| [Цена исполнения](../close_fill_price_sensitivity_2021/README.md) | `--check` |
| [Прогноз и веса](../reachable_guard_forecast_weight_interaction/README.md) | `--check`, `--check-stops` |

На ревизии 8344449 прошли три следующие команды из опубликованного архива с этими же входами. У [четырех комбинаций 2019](../reachable_guard_forecast_weight_interaction_2019/README.md) совпали обычный расчет `--check` и остановка `--check-stop` на 230 закрытиях. У [чувствительности к одному месяцу](../forecast_weight_month_sensitivity/README.md) команда `--check` подтвердила 36 исключений и три группы. [Ревизия](https://github.com/BolgovAlex/vkr-portfolio-research/commit/8344449be20f8d26bd70e025fba5c3571190f5ec)

В заключительном чистом архиве a1dd998 повторены базовый набор из 21 команды, все 10 дополнительных команд выше и `--check` для [годовой поправки к цене](../annual_fill_cost_projection_2021/README.md). Все 32 команды завершились с кодом 0. Семь тестов весов и восемь тестов денежного учета также прошли. [Ревизия](https://github.com/BolgovAlex/vkr-portfolio-research/commit/a1dd998b57b98884b06857523e816c0d2673d7a3)

```sh
python -B -m unittest tools.s07.test_allocation
python -B -m unittest discover -s tests -p 'test_s04*.py'
```

В опубликованном архиве 55cc2a1 штатный `--check` [сравнения пяти стратегий](../joint_policy_regret_ordinary/README.md) подтвердил пять стратегий, три группы и три исключения. Для четырех расчетов повторены еще восемь команд, по одному `--check` с `PYTHONHASHSEED=41` и `PYTHONHASHSEED=73`. Все завершились с кодом 0. [Ревизия](https://github.com/BolgovAlex/vkr-portfolio-research/commit/55cc2a184a6930f9c62cfc1689578541865e6fc5)

- [Единая лента 2019](../transfer_joint_inputs_2019/README.md)
- [Четыре комбинации 2019](../reachable_guard_forecast_weight_interaction_2019/README.md)
- [Годовая поправка к цене](../annual_fill_cost_projection_2021/README.md)
- [Сравнение пяти стратегий](../joint_policy_regret_ordinary/README.md)
