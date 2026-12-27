# R68, Sol 1, США

Расчет для общего условного пути H, B и M с 31.12.2019 по 30.12.2020. Разность B-M по обороту S01 +220,49 п.п. при допуске +25 п.п. (FAIL), по максимальной относительной просадке -1,37 п.п. при допуске +5 п.п. (PASS). Сверены обе оценки NAV для 36 партий и суммы номиналов и комиссий R67. [Фрагмент рукописи](output/section.md)

## Повтор из корня репозитория

CPython 3.13, только стандартная библиотека. На 3.13.2 прошли 11 авторских тестов, 13 файлов output совпали побайтно при двух запусках. Для повтора укажи новый каталог

```sh
p=research/hq_reviews/r68/results/sol_1
shasum -a 256 -c "$p/inputs.sha256"
python3.13 -I -B "$p/test_adapter.py" -q
python3.13 -I -B "$p/run.py" "$PWD" "$PWD/r68-sol1-repeat"
diff -qr "$p/output" "$PWD/r68-sol1-repeat"
```

Ревизия выдачи R68 25d76b8e8e760ef5231ff916e05be01f41d5e37e. Версия годового архива fba6f05fbe67b1d51834559d9e3a492edd50eb5a. [Опись SHA-256](inputs.sha256) фиксирует пять исходных таблиц, описание и контрольные файлы. При отсутствии входа повтор сохраняет UNKNOWN, при расхождении хеша STOP, с первым ключом в квитанции

## Результаты

- [batches.csv](output/batches.csv) и [books.csv](output/books.csv) - знаменатели, оборот по трем базам, абсолютные суммы и годовые сверки
- [limits.csv](output/limits.csv), [turnover_path.csv](output/turnover_path.csv), [turnover_classes.csv](output/turnover_classes.csv) и [reduction_parts.csv](output/reduction_parts.csv) - годовые критерии, описательные накопленные пересечения, вклад видов торговли и нижняя граница снижения номинала
- [daily.csv](output/daily.csv), [concentration.csv](output/concentration.csv), [durations.csv](output/durations.csv), [issue_limits.csv](output/issue_limits.csv) и [breach_episodes.csv](output/breach_episodes.csv) - дневные просадки, частоты и длительности превышений по книгам и выпускам. Длительность в торговых закрытиях, открытый эпизод обрезан границей окна
- [receipt.json](output/receipt.json) - сверка с R67 и статус исходных сценарных условий

Суффикс micro обозначает миллионные доли USD, cents - центы, pp - пункты на процентной шкале (например 80 означает 80%). Поля годового или партийного turnover без pp, micro и строковых суффиксов в books.csv и batches.csv даны в долях единицы, как max_drawdown. Отношения сохранены точными дробями, округление применяется в тексте. Пустая дата означает отсутствие события в окне. Статусы годовых допусков применяются только к наблюдаемому условному пути с 3 б.п. на сторону. Строгий переход по условным событиям STOP, реальные цены и выплаты, новый путь при 10 б.п. и годовые VaR/ES UNKNOWN
