# Независимое ревью C2.1 по R6

Проверенный SHA запуска `3dccc0e80b4bf016c3c5bc487a6864156e1df8bc`, родитель `f0108d68fb4c6c712ac30d4fbc56372d05a225bd`. Блокирующих замечаний нет. Готовность подтверждена для искусственного источника с архивной трассой. Настоящий C3 остается за отдельным решением штаба

## Входы и экономика

Перед чтением результатов сверены чистый отслеживаемый HEAD, первичные SHA-256 R6 и пробы штаба, манифест C21 `8e35e9dd96a7da7f4bf021bee29f1de5b16c0b5ea699c963a6632ad82cbcd1c7`, манифесты C2 и A2, протоколы J1 и J2, байты A2 run и review, календарь и внешняя копия Round10. Штатный префлайт проверил 162 входа и 8 путей загрузки A2. В новой привязке 22 файла и 18 путей загрузки. Среда Mac arm64, CPython 3.13.2, NumPy 2.3.5, SciPy 1.17.0, pandas 2.2.3

Изменения ограничены архивной проводкой, обязательной привязкой заморозки, отдельными режимами review/H2, манифестом и тестами. Байты A2 расчета, J1/J2, J2 selection и traversal, H2 study сохранены

## Результаты

- На чистой исходной C2 проба штаба выявила прежний разрыв: при отсутствии исходного candidates.jsonl функции sealed и require_review принимали комплект, проверка повтора его отклоняла. Дополнительно настоящий CLI старой C2 выпустил квитанцию пересчета после удаления перечня из своей искусственной заморозки
- На кандидате 18 собственных отрицательных CLI-проб дали ноль обращений к хранителю. Оба CLI отклонили отсутствие, усечение и замену перечня, подмену модуля и происхождения, архивный пересчет искусственной заморозки, а также изменение перечня после расчета перед выдачей результата. Дополнительно отклонены чужой ID, чужая и старая внешние квитанции и попытка продолжить архивную команду
- Независимая искусственная лента с 253 искусственными закрытиями на имя прошла по архивному пути со штатными генераторами и М05. Выданы ровно 30.06 и 30.07. Вызваны P23 для первого пакета, J2 для второго, штатная проверка зерен и настоящий независимый допуск. Число вызовов независимого М05 на заморозке, пересчете и H2 равно 5 / 2 / 2. Ненулевая независимая волатильность при всех исполнениях равна 0,00531392595 и 0,00839568627 на двух сигналах. Для этого примера W = 82, N = 1, перечень `5e256b58a0f9de694a00c20476a0e905b62ef5a96a040b18a6ee10184a8238d8`
- Шесть файлов и перечень этой трассы совпали побайтно с отдельно рассчитанной чистой C2 на тех же искусственных ценах и настоящем риске. Архивный пересчет и H2 завершились без хранителя, H2 подтвердил паритет и допуск совпавшей заявки. Тесты кандидата также подтвердили один ранний запрос при отказе на первом сигнале и ноль отправленных запросов при попытке обратиться к поздней дате
- Прошли 42 теста кандидата. Независимый малый контроль повторил 506 задач, 1 047 векторов и 12 024 явные маски. H2 сохранил A → B → C и 8 / 4 / 7 USD, на границе округления остался UNKNOWN. Большой повтор кандидата и независимый оракул подтвердили N = 853 776, W = 862 270, 119 528 809 байт, канон `ba19d93ce16ab774764707983beb07f4092c9f264081e770d691916196dc9799`
- Независимый архивный повтор P23 на 5b81cbbc совпал с принятой квитанцией, оба Pipe-теста прошли, журнал Pipe подтверждает 22 сессии и SHA книги `707b57ed1d5b1751f0d0e6e4e15dad84888707840b4883626dd33f5ebc13595e`

## Команды

Запуск из ENGINE в восстановленной среде Mac с PYTHON и OVERLAY. C2_REPO указывает на чистую C2, C21_REPO на проверенный SHA C21, A2_REPO на чистую A2, HQ на отдельную копию скриптов штаба. REVIEW_DIR содержит два скрипта этого ревью. OUT - существующий приватный каталог вне Git

```sh
set -eu
umask 077
export OVERLAY
base=research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution
stage=research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution
export PYTHONPATH="$OVERLAY:$PWD:$A2_REPO/research/algorithm_growth/annual_joint_caps:$A2_REPO"
"$PYTHON" -B -m "$stage.reproduce"
"$PYTHON" -B -m unittest -v "$stage.test_p23_pipe"

export PYTHONPATH="$OVERLAY:$PWD:$C2_REPO/research/algorithm_growth/annual_joint_caps:$C2_REPO"
"$PYTHON" -B "$HQ/probe_c2_journal.py" --repo "$C2_REPO"
"$PYTHON" -B "$C2_REPO/$base/j2/independent/oracle.py"
"$PYTHON" -B "$REVIEW_DIR/risk_reference.py" "$OUT/risk-reference"

export PYTHONPATH="$OVERLAY:$PWD:$C21_REPO/research/algorithm_growth/annual_joint_caps:$C21_REPO"
"$PYTHON" -B -m "$stage.reproduce" --check-inputs
"$PYTHON" -B "$REVIEW_DIR/verify_c21.py" --out "$OUT/cli" --repo "$C21_REPO" --commit 3dccc0e80b4bf016c3c5bc487a6864156e1df8bc
"$PYTHON" -B "$REVIEW_DIR/risk_reference.py" "$OUT/candidate-risk" --compare-to "$OUT/risk-reference"
"$PYTHON" -B -m unittest -v "$stage.j2.test_archive_c21" "$stage.j2.test_binding_c21" "$stage.j2.test_offline_c21" "$stage.j2.test_handoff" "$stage.j2.test_selection" "$stage.h2.test_h2"
"$PYTHON" -B "$C21_REPO/$base/j2/independent/compare_small.py"
mkdir "$OUT/large"
"$PYTHON" -B -m "$stage.j2.large" --out "$OUT/large"
```

| Журнал или скрипт | SHA-256 |
| --- | --- |
| verify_c21.py | `4dc6e1103cffcaa50e983806421c99a3ed864f6a09b6e29fe00aaf4c0e2295eb` |
| risk_reference.py | `26b6d7740a726031464efc2bbb87359bba15d5b04dde7815a16d98f745c09817` |
| source-sha.log | `283f054dd18eb041349da16d4b809875953a4fb608e629935540eb8405ec05fc` |
| baseline.log | `e275e0ba79fd8a11dac2fab8a0308e101db55464aa670aea2f25c86716786fa5` |
| legacy-smoke.log, ожидаемая ошибка старой C2 | `2b5f7a4d5b9ba2a4716259299f5288a81e5cf404ed222da2a682dc075fc86df2` |
| candidate-cli.json | `b987824f59dacbc220b8cffde8a38ad01239a9be81ff33bddefbbcf67520795f` |
| candidate-risk.json | `4dd862efa9c490ebe5cf09b0a23b3c29f13eb9da3314e037bca70b28da74a4d4` |
| suite.log, с временем | `e7839c1c48c8c360d93f12ac2948e0df3ecafdc1c9942a1e6f50b3e290e9385f` |
| oracle.json | `ad96efd5bc2183b8a852ea2a8c13b10b26703e5b8c4385889feeec5421553eb7` |
| small.json | `1895755ae2759061b3150aa3898f2ce2189746c39993ab7898b07dd06d74213b` |
| large.json | `5d63c4c63d0510a25ab860d7eb92c6e935a85e065f6f15de2df52d6c98d8d6ec` |
| p23.log | `c28aa7feb908df7c0cb7cfb05136a661dcd1195e1b404a8b217926025622fb1a` |
| p23-pipe.log, с временем | `27357933221862faa2b05375a1a671420317b2cdc6a2c6f06d139c6bc4f8e76e` |
