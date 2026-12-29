# Project Proposal и защита ВКР

Александр Болгов, ПМИ ФКН НИУ ВШЭ

[Годовые результаты США и ответы к защите](US_RESULTS.md)

Текущая [рукопись и аннотации](../MANUSCRIPT.md) и [план опытов](../../research/mop_dynamic_policy/EXPERIMENT_PLAN.md) задают содержание нового комплекта. Материалы ниже подготовлены для прежней постановки. Демо М08 показывает расчет удержания позиций после одного сигнала. Proposal обновляется к рабочему сроку на принятых к нему результатах и плане работ. Доклад и слайды защиты собираются после приемки основных расчетов

| Что открыть | Для чего |
| --- | --- |
| [Project Proposal](PROJECT_PROPOSAL.docx) | [исходный текст](PROJECT_PROPOSAL.md) | Полный английский текст. 2195 слов основной части, аннотация 181 слово, 13 процитированных англоязычных источников |
| [Слайды Project Proposal в PPT](PROJECT_PROPOSAL_TALK.ppt) | [версия PPTX](PROJECT_PROPOSAL_TALK.pptx) | Шесть слайдов и английские заметки для подготовки доклада на 6 минут |
| [Слайды ВКР](VKR_DEFENSE.pptx) | [доклад и ответы комиссии](DEFENSE_QA.md) | Десять слайдов по результатам и ровно 10 минут по плану, включая демонстрацию |
| [Демо М08](M08_DEMO.md) | [252 сессии](M08_DEMO_252.png) | [756 сессий](M08_DEMO_756.png) | Свежее воспроизведение и резервные кадры для показа без сервера |
| [Архив расчетов и карта приемки](../../archive/submission/README.md) | Рукопись ВКР, точные сводки, команды, данные для проверки и формальные статусы |

## Project Proposal

Структура и объем сверены с регламентом ШИЯ на 2026/27. Письменный текст принимают в DOCX или PDF, регламент указывает оригинальность от 80%. У ШИЯ указан срок 1 марта 2027 года, ПМИ публикует 10 марта. До сверки расписания группы рабочий срок - 1 марта. PPT отправляется за два рабочих дня по каналу программы. [Регламент ШИЯ](https://hum.hse.ru/cept/projectproposals) | [Сроки ПМИ](https://www.hse.ru/ba/ami/vkr)

Доклад и вопросы идут на английском. Ориентир 5-7 минут на доклад и 2-10 минут на обсуждение. Оценка складывается из текста 40%, доклада 30% и неподготовленной дискуссии 30%. Дискуссия является блокирующим элементом. Заметки нужны для репетиции, доклад произносится своими словами. [ПУД ПМИ](https://www.hse.ru/edu/courses/1163564467) | [Регламент ШИЯ](https://hum.hse.ru/cept/projectproposals)

Английская версия содержит фактическое раскрытие генерации, используемую модель в доступном обозначении и исходный запрос в сноске. Указанный объем относится к текущему тексту. Перед подачей автор проверяет формулировки, долю самостоятельного текста и точное обозначение модели, а допустимость использования учитывает требования курса. Личный срок в LMS и финальное согласование остаются открытыми. [Регламент ВШЭ](https://www.hse.ru/docs/922831988.html)

### Questions for the English discussion

- **Where is the contribution?** The fixed-batch model gives a sharp threshold-exceedance bound for a specified information partition and constructs an admissible rule that reaches it. The comparison across information classes shows when the estimate changes
- **Why does the proof give a maximum?** A single pattern must apply within each observation cell. Summing the largest attainable mass in each cell bounds every rule. Selecting a maximizing pattern separately in every cell attains the sum
- **What did the Kelly comparison establish?** The conditional development run did not establish a net advantage. The result for the reserved period is open because none of its 48 months met the joint data conditions
- **Why is there a separate loss estimate in M08?** The app replays the risk of holding the positions reached after one signal. The annual study simulates the strategy making new decisions along the entire path

## Защита ВКР

В прежнем выпуске основной доклад опирался на 10 слайдов и короткий сценарий М08 на 80 секунд. Двухминутный вариант показывает отмену и отказ расчета, кадры содержат агрегаты без исходных рядов. Для защиты по новой теме пример и тайминг сверяются после принятия исследования [Программа практики ПМИ](https://www.hse.ru/mirror/pubs/share/1213817088.pdf), [порядок ГИА ПМИ](https://www.hse.ru/ba/ami/assessment)

Десять минут - тайминг репетиции. Официальный формат и личную дату следует сверить по расписанию ГИА 2027. Отдельные условия подачи и сроки перечислены в карте приемки. [Календарь ПМИ](https://www.hse.ru/ba/ami/vkr), [текущая приемка](../../archive/submission/STAGE_UPDATE.md#приемка-s02-s12), [комплект R31](../../archive/submission/r31/README.md)
