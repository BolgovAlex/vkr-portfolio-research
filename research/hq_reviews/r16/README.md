# R16. Штаб ВКР

[Пять заданий](HQ_REVIEW_R16.md)

[Приемка R15 и новые расчеты](CHECKS.md)

[Протокол четырех проверок](PROTOCOL.md)

## Полная передача R15

| Работа | Что хранится в Git | Исходная проверенная ревизия | Итоговая ревизия исполнителя |
| --- | --- | --- | --- |
| A19 | [Код, 218 ключей, исключения и ревью](../../mop_dynamic_policy/a19_r15/) | d764fd54ac39c4ca7bb333e736f28d609717242d | 747a45112040664309b57a83624a00b8d320db97 |
| D20 | [50 событий, реестр, инцидент и проверки](../../dividends/d20/) | 20b83a842a4ad117458c0e633b64687fb65e536b | bd617016fb2ffaa00d68b882c98aa5278aa48bc0 |
| N2 | [Расчет и ревью](../../mop_dynamic_policy/lot_boundary_n2/), [пять выходов](../../mop_dynamic_policy/lot_boundary_n2/package/) | 28039b906b5222f67ceefb421884040785dd72da | 12456b7ff592fd0e07235158a7a4689ed95d65f3 |
| A21 | [Код и ревью](../../mop_dynamic_policy/auction_capacity_a21/), [шесть выходов](../../mop_dynamic_policy/auction_capacity_a21/output/), [три таблицы A20](../../mop_dynamic_policy/a20_r14b/) | cbbc0eb73dcc8d2e729b2399f9a55ec4a08ed1c5 | 8b1d8f5f0a71297468d32170fa359e32eb81e098 |
| M2 | [Публичный эксперимент](../../../archive/s09/S09_M2/), [семь входов, журнал и строки контрольной книги](M2_work/) | f111c49340feb493f1f982a705eec43cc03f096c | e7528f8ecdd24e4b83f315183fb5df60c07eebe6 |

В таблице сохранены исходные идентификаторы для сверки с карточками. Первые четыре истории локальны. Для получения файлов использовать ссылки и публичную ревизию выпуска. Расчетные выходы совпадают побайтно. В публичной копии убраны личные пути, проверки A19 и A21 привязаны к опубликованным коммитам. Первоначальные хеши входов сохранены. Для A19 и D20 в Git включены таблицы, реестры, ссылки и описи. Частные снимки сторонних источников нужны для полной проверки каждой исходной страницы

Публичная фиксация A20 и описи A21 - 36019eb04f0d74e5935959a3b6f7a913c38ab94e

Публичные расчеты четырех работ - d1e36d053d529f7b8093b728e4ea7bc6f533da71

Полный каталог M2_work - 42465641c69edd206923a885ae3f1fa5458343d6

SHA-256 полученного S09_M2_evidence.zip - 954a7e8fa14f99eb49bf027bec520074fec60759c380bda075d4219b79d513b3. Для повтора этот ZIP больше не нужен. Семнадцать файлов work сохранены отдельно с исходными байтами, вложенный Git bundle соответствует опубликованной истории M2

## Повтор без торговли

Из полного клона с историей, исходными переводами строк и рабочей папкой на версии этого выпуска. Не запускать движок, prepare.py, run.py из S09_M2 и сборщики внешних источников. Имена PY, PY_N2 и PY_HQ ниже означают пути к интерпретаторам. Для проверок M2 и сертификата использован CPython 3.13.16 со стандартной библиотекой. Для N2 использован CPython 3.13.2, NumPy 2.3.5, pandas 2.2.3, PyArrow 21.0.0, SciPy 1.17.0 и threadpoolctl 3.6.0. Для проверки поддержки использованы CPython 3.13.2 и PyArrow 22.0.0. Для A19 дополнительно нужен pypdf 5.9.0

```sh
U="$PWD/research/hq_reviews/r16"
Q="$PWD/research/hq_reviews/r15"
P="$PWD/research/mop_dynamic_policy"

"$PY" -I -S -B "$U/kkt.py" "$PWD"
"$PY_HQ" -I -B "$U/support.py"
"$PY" -I -S -B S09_M2/check.py --base "$PWD"
"$PY" -I -B "$P/auction_capacity_a21/verify.py" "$PWD" "$PWD" --check
"$PY" -I -B "$P/auction_capacity_a21/probes.py" "$PWD" "$PWD"
"$PY_HQ" -I -B "$P/auction_capacity_a21/check_hq.py" "$PWD" "$PWD"
"$PY_N2" -I -B "$P/lot_boundary_n2/run.py" --base "$PWD" --hq "$Q" \
  --output "$P/lot_boundary_n2/package" --check
"$PY" -I -B research/individual_d20/verify.py --check
"$PY" -I -B research/individual_d20/hq_safe_check.py
```

Для полной проверки M2 указать RAW - путь к [публичному архиву v1](https://github.com/BolgovAlex/vkr-portfolio-research/releases/download/data-release-v1-2026-11-17/data_release_v1_raw_20261117.zip). Используются только 11 сверенных страниц дивидендов. При отсутствии M1 в локальном Git получить ревизию 2b21a4c1bc3914da30624a8113583ad9ae208a6f из ветки research/s09-m1-compatibility. Нужен также доступ к исходным объектам BASE и дерева штаба R15

```sh
TMP_M2=$(mktemp -d)
git show 2b21a4c1bc3914da30624a8113583ad9ae208a6f:S09_M1/witness.json > "$TMP_M2/witness.json"
"$PY" -I -S -B S09_M2/check.py --base "$PWD" --work "$U/M2_work" --raw "$RAW" \
  --hq "$Q/results.json" --witness "$TMP_M2/witness.json"
```

В полном режиме ожидать PASS saved rows при сохраненном статусе UNKNOWN. Для сравнения с нативной интерполяцией именно на проверенном Mac можно добавить --mac к kkt.py, используя PY_N2 без -S. Эта проверка отдельно от общего сертификата

[Внешние входы A19](../../mop_dynamic_policy/a19_r15/inputs.json) и [реестр D20](../../dividends/d20/source_registry.json) проверяются по инструкциям соответствующих работ только при наличии разрешенных копий. Отсутствие такой копии оставляет соответствующую внешнюю проверку открытой. Нельзя восстанавливать историческую версию сегодняшним ответом по тому же адресу
