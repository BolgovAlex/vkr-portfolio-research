# Воспроизводимый комплект ВКР R21

R21 добавляет повтор S06 и историческое удержание позиций М08. Манифест фиксирует ревизию исходников, хеши входов и контрольных примеров. Проверки и экземпляр приложения R20 доступны в тех же каталогах

- S06 - 232 совместных блока для 322 выпусков, 16 годовых путей и общие сценарии Келли и Марковица на трех сигналах. Сохранены два NPZ нового повтора. Ранние NPZ, для которых известны только исходные хеши, по-прежнему отсутствуют
- М08 - 252 последующих закрытия после условной покупки 02.01.2020. Марковиц +26,88% при сценарном VaR 95% −16,66%, Келли +28,52% при VaR −12,09%. Сравнение относится к фиксированным позициям в разработочном 2020 году. В историческом счете дивиденды начисляются отдельно. В сценариях полная доходность приближена скорректированными ценами

## Проверка распаковки

Команды запускаются из корня распаковки. Для М08 дополнительно нужен requests версии 2.32.5 из требований исследовательского ядра

```sh
python3.12 -m venv /path/to/r21-env
/path/to/r21-env/bin/python -m pip install -r checks/r17_build/requirements.txt requests==2.32.5
/path/to/r21-env/bin/python -B checks/r21_build/package.py verify
/path/to/r21-env/bin/python -B checks/r21_build/package.py verify --s06-inputs /path/to/frozen-s06
/path/to/r21-env/bin/python -B checks/r21_build/package.py prepare-m08 \
  --source /path/to/authorized-m08-inputs --output /path/to/new-m08
cd /path/to/new-m08
/path/to/r21-env/bin/python -B verify_replay.py
/path/to/r21-env/bin/python -B -m research.completion.m08.app.holding_control.audit --check
```

Для проверки интерфейса в подготовленном каталоге используйте инструкции из `research/completion/m08/app/holding_control/README.md`. Для проверки S06 и чистого запуска М08 нужны [внешние входы](EXTERNAL.md). Команда verify без дополнительных параметров проверяет пакет и не требует внешних данных

## Сборка

Запустите сборщик из R21. Нужны исходный R20, копия исходников на ревизии из [манифеста](manifest.json) и файлы из его раздела replayed_files по указанным путям

```sh
python3.12 -B checks/r21_build/package.py build \
  --base-zip /path/to/VKR_REVIEW_2026-11-29_R20.zip \
  --repo-root /path/to/source-snapshot --output /path/to/VKR_REVIEW_2026-11-29_R21.zip
```

Готовность итогового сравнения и формальной подачи указана отдельно в корневом реестре этапов
