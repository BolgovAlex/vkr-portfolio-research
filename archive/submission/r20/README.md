# Воспроизводимый комплект ВКР R20

R20 обновляет расчетные доказательства R19. [Манифест](manifest.json) фиксирует ревизию исходников, отпечатки Git и контрольные суммы входов. [Внешние входы и команды загрузки](EXTERNAL.md)

## Результаты

- S02 - помесячная карта из 443 строк повторяется из 20 сохраненных входов. При пороге 200 выпусков раннее покрытие выросло с 46 до 47, 54 и 87 месяцев из 120. [Покрытие и повтор](../../../research/stages/s02/reconciled_coverage/README.md)
- S03 - повтор по 49 квартальным ZIP SEC охватывает 2 587 ключей и 27 424 строки. В архивах совпали 2 569 пар CFO и активов вместе с реквизитами подачи, еще 18 ключей проверены по первичным формам. [Полный повтор](../../../research/stages/s03/sec_quarter_audit/full_replay/wayback/README.md)
- S09 - восстановлены оставшиеся номинальные дневные оценки, подтвержден учет дробления HSIC 2:1 и пересчитан остаток неизвестных прав. Покрытие входа достаточно в 19 из 46 окон. Для всех возможных остатков полное покрытие отсутствует. Остаются 33 пары с неизвестным правом и 668 неизвестных статусов выхода. [Последние оценки HPE](../../../research/algorithm_growth/round6/hpe_april_marks/README.md) · [Остаток прав](../../../research/algorithm_growth/round6/remaining_rights/README.md)

## Проверка распаковки

Создайте окружение за пределами распаковки. Проверено на Python 3.12 и зависимостях [R17](../r17/requirements.txt)

```sh
python3.12 -m venv /path/to/r20-env
/path/to/r20-env/bin/python -m pip install -r checks/r17_build/requirements.txt
/path/to/r20-env/bin/python -B checks/r20_build/package.py verify --replay-s02
/path/to/r20-env/bin/python -B checks/r20_build/package.py verify --sec-quarters /path/to/sec-quarters
/path/to/r20-env/bin/python -B checks/r20_build/package.py verify --replay-s09 \
  --frozen-inputs /path/to/r19-frozen-inputs
```

Без параметров повтора команда проверяет контрольные суммы, отпечатки исходников и локальные ссылки. Повторы работают в отдельных временных каталогах. Для оценки права, исполнения заявки и итоговой приемки S10 нужны дополнительные данные и проверки по [состоянию этапов](../STAGE_UPDATE.md)

## Сборка

Запустите сборщик из уже распакованного R20. Передайте исходный неизмененный R19, путь к снимку исходников на ревизии из манифеста и новый путь для ZIP

```sh
python3.12 -B checks/r20_build/package.py build \
  --base-zip /path/to/VKR_REVIEW_2026-11-29_R19.zip \
  --repo-root /path/to/source-snapshot \
  --output /path/to/VKR_REVIEW_2026-11-29_R20.zip
```
