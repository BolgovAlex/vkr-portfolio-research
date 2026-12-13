# C2.1 - готовность первой архивной фазы J2

Решение [R6, C21](https://github.com/BolgovAlex/vkr-portfolio-research/blob/2ab0e1b9cf2a5ff71055ea7b4245270acbfd8d41/research/hq_reviews/r6/HQ_REVIEW_R6.md#c21). База `f0108d68fb4c6c712ac30d4fbc56372d05a225bd`, проверенный чистый SHA запуска `3dccc0e80b4bf016c3c5bc487a6864156e1df8bc`

Архивная команда использует подготовщик P19, режим 1 base, штатные проектные пути и независимую оценку М05. Первый пакет строится через P23, второй поиск использует J2 с `j2-work-v1` и квотами W = 2 000 000, N = 1 000 000. Команда первой фазы принимает только две границы 30.06 и 30.07.2021, завершается на блокере или `awaiting_independent_review`

Повтор и H2 работают по замороженной книге, окну и проверенному перечню без хранителя. Привязка v2 включает происхождение ленты, среду, чистый код, ID попытки, шесть файлов и обязательный `candidates.jsonl` с версией, числом строк, размером и SHA-256. Внешняя квитанция привязана ко всему комплекту. При замене входов между проверками повтор не выдает квитанцию, H2 сохраняет отказ. У архивной тестовой ленты свой источник `p19-mode1-base-fixture`

## Выполненные контроли

- На исходном C2 штатный probe воспроизвел прием заморозки и внешней квитанции без исходного перечня. На кандидате отсутствие, усечение и замена перечня, подмена источника и кода, чужой ID и старый формат блокируют повтор и H2. Прошли 42 теста и 18 независимых отрицательных CLI-проб с нулем обращений к хранителю. [Исходная проба штаба](logs/c21-hq-baseline.log), [независимые отказы](logs/c21-review-cli.json)
- Искусственная лента с настоящими P23, проектными путями и М05 дошла до `awaiting_independent_review`. Первый пакет совпал с отдельным проходом P23. В трассе два вызова расчета путей, две проверки зерен, пять штатных независимых оценок М05, один второй выбор J2 и допуск пакета. В каждом окне 768 и 4 096 путей с нулевым пересечением. В проверочном J2 W = 82, N = 1, перечень `5e256b58a0f9de694a00c20476a0e905b62ef5a96a040b18a6ee10184a8238d8`
- Выданы ровно 30.06 и 30.07. При раннем отказе запрошен только первый срез, запрос поздней даты не передан хранителю. Офлайн пересчет и H2 совпали, обращений к хранителю 0. [Трасса исполнителя](logs/c21-access.jsonl), [независимое ревью](C21_INDEPENDENT_REVIEW.md)
- P23, независимая денежная сверка и Pipe совпали с принятыми квитанциями. В каждой книге 22 сессии, исполнений 45 / 45 / 55, NAV 99 999,641862 / 99 999,641862 / 100 017,196519 USD. [Журнал P23](logs/c21-p23.log), [сводка Pipe](logs/c21-p23-pipe.json)
- Крупный синтетический контроль и независимый оракул повторили 853 776 векторов, W = 862 270, 119 528 809 байт и SHA-256 `ba19d93ce16ab774764707983beb07f4092c9f264081e770d691916196dc9799`. Малый независимый контроль совпал на 506 задачах и 12 024 явных масках. [Крупная сводка C2](logs/large.json), [малый контроль](logs/independent-small.json)

## Входы и повтор

[Манифест C2.1](manifest_c21.json) задает ревизии и SHA-256 R6, HQ probe, A2, J1 и J2, движка, календаря, Round10 и квитанций P23. Нужна сохраненная среда CPython 3.13.2 на macOS arm64, NumPy 2.3.5 и SciPy 1.17.0 с Accelerate, pandas 2.2.3. Сверены 162 входа и 8 исходных путей загрузки A2. В новой привязке сверены 22 файла и 18 путей загрузки

`OVERLAY`, `ENGINE`, `PYTHON` берутся из [сборки A2](../README.md#сборка-окружения). `A2_REPO` указывает на чистую копию 5b81cbbc, `C2_REPO` на исходную f0108d68, `C21_REPO` на чистую копию кода C2.1, `HQ` на research/hq_reviews/r6 снимка 460b377. `P37_STORE` указывает на приватный каталог вне Git

```sh
set -eu
umask 077
cd "$ENGINE"
export OVERLAY
stage=research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution
area=research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution
out=$(mktemp -d "$P37_STORE/C21.XXXXXXXX")
export PYTHONPATH="$OVERLAY:$PWD:$A2_REPO/research/algorithm_growth/annual_joint_caps:$A2_REPO"
"$PYTHON" -B "$HQ/probe_c2_journal.py" --repo "$C2_REPO"
"$PYTHON" -B -m "$stage.reproduce"
"$PYTHON" -B -m unittest -v "$stage.test_p23_pipe"

export PYTHONPATH="$OVERLAY:$PWD:$C21_REPO/research/algorithm_growth/annual_joint_caps:$C21_REPO"
"$PYTHON" -B -m unittest -v "$stage.j2.test_archive_c21" "$stage.j2.test_binding_c21" \
  "$stage.j2.test_offline_c21" "$stage.j2.test_handoff" "$stage.j2.test_selection" "$stage.h2.test_h2"
mkdir "$out/large"
"$PYTHON" -B -m "$stage.j2.large" --out "$out/large"
"$PYTHON" -B "$C21_REPO/$area/j2/independent/oracle.py"
"$PYTHON" -B "$C21_REPO/$area/j2/independent/compare_small.py"
```

## Команды архивной фазы после отдельного решения C3

В этой сдаче запуск выполнен только с искусственным поставщиком на границе архивного пути. Конкретный рыночный результат на 30.07 и фактический N проверяются отдельным опытом C3. Ожидание 788 352 векторов дано принятым C1

```sh
test "$(git -C "$C21_REPO" rev-parse HEAD)" = 3dccc0e80b4bf016c3c5bc487a6864156e1df8bc
attempt_dir=$(mktemp -d "$P37_STORE/C3.XXXXXXXX")
"$PYTHON" -B -m "$stage.j2.run" --archive-freeze --out "$attempt_dir/frozen"
"$PYTHON" -B -m "$stage.j2.review" --archive --frozen "$attempt_dir/frozen" --out "$attempt_dir/independent.json"
attempt_id=$("$PYTHON" -B -c 'import json, sys; from pathlib import Path; print(json.loads(Path(sys.argv[1]).read_bytes())["id"])' "$attempt_dir/frozen/attempt.json")
"$PYTHON" -B -m "$stage.h2.run" --archive --frozen "$attempt_dir/frozen" \
  --j2-review "$attempt_dir/independent.json" --attempt-id "$attempt_id" --out "$attempt_dir/h2"
```

**Стоп C2.1**. Штатный P23 и искусственные проверки завершены. Настоящий префикс P37, август и годовой опыт закрыты решением R6

## Публикуемые скрипты ревью

Копии в [independent_c21](independent_c21) отформатированы после независимой проверки. Повтор дал те же журналы побайтно. SHA-256 `risk_reference.py` `4f4f80b0c1a1d290949c248c0b93a5f99263668fb9ffb29c9bcc88b3457ecd27`, `verify_c21.py` `304e35df5a76f96a8778ba8f713ecf3233531c48a625858b8ebaf7cac4c0b8c7`. [Сверка архивной трассы](logs/c21-review-risk.json)
