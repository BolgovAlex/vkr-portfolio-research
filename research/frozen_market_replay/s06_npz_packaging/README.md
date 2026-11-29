# S06. Проверка упаковки примеров сценариев

Архивные квитанции содержат размеры и SHA-256 двух NPZ. Новые файлы отличаются размерами и хешами. Проверено, восстанавливает ли исходные хеши смена стандартной библиотеки сжатия и признака платформы ZIP при тех же данных NPY. [Исходная квитанция сценариев](https://github.com/BolgovAlex/vkr-portfolio-research/blob/a3bd1ec4bee7ec287fdae4e4d67590d4c9fd5c11/research/s06_scenarios/verification.json) · [Исходная квитанция путей](https://github.com/BolgovAlex/vkr-portfolio-research/blob/a3bd1ec4bee7ec287fdae4e4d67590d4c9fd5c11/research/s06_paths/verification.json)

| Файл | Исходный размер, байт | Размер после каждого из четырех вариантов, байт |
| --- | ---: | ---: |
| example_joint_scenarios.npz | 2 666 403 | 2 666 276 |
| example_paths.npz | 13 258 736 | 13 259 030 |

Для каждого архива использованы zlib 1.2.12 и 1.3.1 на стандартном уровне сжатия, для каждой библиотеки записан заголовок ZIP с признаком Windows и Unix. При каждом значении признака платформы две библиотеки дали одинаковый хеш. Изменение признака платформы меняет хеш, размер сохраняется. Все варианты сохраняют порядок и байты файлов NPY. Ни одна из восьми комбинаций «архив, библиотека, признак ZIP» не дала ожидаемый SHA-256. [Хеши ZIP и NPY](result.json)

В инструкции исходного выпуска указана контрольная среда Windows с Python 3.13.2. В сборке CPython 3.13.2 для Windows зафиксирована zlib 1.3.1. Точные параметры исходного запуска S06 в его квитанциях отсутствуют. Тест проверяет два фактора упаковки. Для вывода о том, какие числа отличались между выпусками, нужен хотя бы один исходный массив либо повтор с нужным хешем целого файла. [Контрольная среда](https://github.com/BolgovAlex/vkr-portfolio-research/blob/a3bd1ec4bee7ec287fdae4e4d67590d4c9fd5c11/SETUP.md) · [Зависимости сборки CPython](https://github.com/python/cpython/blob/v3.13.2/PCbuild/get_externals.bat)

Точные пути обоих примеров отсутствуют в истории ветки по умолчанию. При создании каталогов файлы NPZ уже были исключены настройками Git. [Исключение сценариев](https://github.com/BolgovAlex/vkr-portfolio-research/blob/7b4da73b6679d5c9ecdd2b93cea27943e3f4c595/research/s06_scenarios/.gitignore) · [Исключение путей](https://github.com/BolgovAlex/vkr-portfolio-research/blob/8556e97ee9f7b991bd14f9f88ee93cb624723416/research/s06_paths/.gitignore) · [Проверенные локальные источники](../example_npz_availability.json)

## Повтор

Нужны две копии NPZ локального повтора с хешами из квитанции и сборка [zlib 1.3.1](https://www.zlib.net/fossils/zlib-1.3.1.tar.gz). SHA-256 исходников zlib 9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23. В каталоге исходников zlib выполните однократно ./configure --static и make libz.a. Из корня репозитория соберите и запустите контроль

```sh
cc -O2 -I /path/to/zlib-1.3.1 tools/repro/audit_s06_npz_deflate.c \
  /path/to/zlib-1.3.1/libz.a -o /path/to/deflate-1.3.1
python3.12 -B -m tools.repro.audit_s06_npz_packaging \
  --compressor /path/to/deflate-1.3.1 --output /path/to/result.json
```

Проверено на Python 3.12.14 с системной zlib 1.2.12. Контрольная перепаковка с этой библиотекой и признаком Unix обязана совпасть с каждым локальным NPZ побайтно
