"""Archive chat handoffs and reconcile proposals with the project's requirements.
No model fitting, strategy evaluation, or change to input market observations.
"""
from pathlib import Path
import json, hashlib, csv, re, html, sys

ROOT=Path(__file__).resolve().parents[1]
R=ROOT/'research'; DATE='2026-11-13'
RECEIVED=R/'received'/DATE; REVIEW=R/'reviews'; REVIEW.mkdir(exist_ok=True);RECEIVED.mkdir(parents=True,exist_ok=True)
def sha(b):return hashlib.sha256(b).hexdigest()
def dump(p,d):p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
def read(p):return json.loads(p.read_text(encoding='utf8'))
sources=[('package_a.md',Path(r'C:\Users\bolgo\Downloads\Пакет A Исследовательская ВКР по инвестиционному портфелю.md')),
         ('package_b.md',Path(r'C:\Users\bolgo\Downloads\VKR_Package_B.md')),
         ('preparation_summary.md',Path(r'C:\Users\bolgo\.codex\attachments\18d1ed53-57e8-4f29-aef2-ab615c0d06d8\Вставленный текст.txt'))]
archived=[]
for name,p in sources:
    b=p.read_bytes();target=RECEIVED/name
    if target.exists() and target.read_bytes()!=b:raise RuntimeError(f'Refusing to overwrite a different source snapshot: {target}')
    target.write_bytes(b)
    archived.append({'id':name,'original_path':str(p),'file':str(target.relative_to(ROOT)).replace('\\','/'),'bytes':len(b),'sha256':sha(b),'status':'Received chat output; statements and reading claims need source-specific verification; not student approval'})
dump(RECEIVED/'manifest.json',{'received_on':DATE,'files':archived})

integrity=[]
for f in read(ROOT/'data/pilot_us_stocks/manifest.json')['files']:
    path=ROOT/'data/pilot_us_stocks'/f['file'];actual=sha(path.read_bytes())
    integrity.append({'file':f['file'],'matches_manifest':actual==f['sha256'],'sha256':actual})
assert all(x['matches_manifest'] for x in integrity)
events=[json.loads(x) for x in (ROOT/'data/pilot_us_stocks/corporate_actions.jsonl').read_text(encoding='utf8').splitlines() if x.strip()]
selected=[x for x in events if (x['ticker']=='AAPL' and x['date'] in ['2020-08-07','2020-08-31']) or (x['ticker']=='PFE' and x['event_type']=='splits')]
with (ROOT/'data/pilot_us_stocks/prices_daily.csv').open(encoding='utf8',newline='') as f:
    rows=list(csv.DictReader(f))
price_examples=[x for x in rows if x['ticker']=='AAPL' and x['date'] in ['2020-08-28','2020-08-31']]
assert len(rows)==57360 and len({x['ticker'] for x in rows})==12

interval_path=ROOT/'.research_work/sp500_intervals_received.csv'
with interval_path.open(encoding='utf8',newline='') as f:intervals=list(csv.DictReader(f))
interval_check={'rows':len(intervals),'unique_tickers':len({x['ticker'] for x in intervals}),
                'missing_start_dates':sum(not x['start_date'] for x in intervals),
                'reversed_closed_intervals':sum(bool(x['end_date']) and x['end_date']<x['start_date'] for x in intervals),
                'sha256':sha(interval_path.read_bytes()),'provenance':'.research_work/sp500_intervals_provenance.json',
                'limit':'Schema/count/basic date ordering only. Historical correctness, announcement times, permanent IDs and complete market coverage not established.'}
assert interval_check['rows']==1262

# Two arithmetic checks of conventions, not historical portfolio experiments.
split_example={'basis':'Synthetic already split-adjusted series: price 25 before and after event, quantity 10',
               'consistent_nav_before':10*25,'consistent_nav_after':10*25,
               'incorrect_nav_if_quantity_is_also_multiplied_by_four':40*25}
assert split_example['consistent_nav_before']==split_example['consistent_nav_after']
claim_example={'basis':'Synthetic one-share cash dividend: price 100 -> 99, dividend claim 1, payment later',
               'nav_before':100,'nav_on_ex_date':99+1,'nav_after_payment':99+1,'spendable_dividend_before_payment':0}
assert claim_example['nav_before']==claim_example['nav_on_ex_date']==claim_example['nav_after_payment']
evidence={'date':DATE,'scope':'Source review, local integrity and small arithmetic checks; no strategy experiment',
          'local_integrity':integrity,'pilot_rows':len(rows),'pilot_tickers':12,'provider_events':selected,
          'provider_prices':price_examples,'sp500_intervals':interval_check,
          'synthetic_checks':[split_example,claim_example],
          'primary_checks':[
            {'url':'https://investor.apple.com/dividend-history/','read':'Table header and 2020 rows','verified':'Amounts explicitly not split adjusted; August 2020 dividend 0.82, split 4:1, later dividend 0.205; columns Declared/Record/Payable, not Ex-date'},
            {'url':'https://www.sec.gov/Archives/edgar/data/78003/000119312520298356/d72492d8k.htm','read':'Item 2.01 and distribution terms','verified':'Distribution of approximately 0.124079 VTRS shares per PFE share; provider 1054:1000 cannot be assumed to mean more PFE shares'},
            {'url':'https://github.com/fja05680/sp500/blob/master/README.md','read':'Files and Notes 1-5; full interval CSV via connector','verified':'Historical index-membership candidate and 1262 interval rows; author documents reconstruction limitations'},
            {'url':'https://arxiv.org/html/2410.23536v1','read':'2.2 and Data at beginning of section 4','verified':'Displayed transaction cost is TC(u) based on investments; empirical stock list uses 2022 year-end names for a sample beginning in 2022','limit':'Not a proof audit, implementation reproduction or verification of journal version'}]}
dump(REVIEW/f'{DATE}_package_evidence.json',evidence)

findings=[
 {'id':'R01','severity':'required_scope','title':'Годовой VaR нельзя заменить месячным',
  'source':'preparation_summary.md: разделы Kelly/VaR и Отклонено из минимальной версии',
  'finding':'Параметризуемый VaR с пользовательским горизонтом обязателен; годовой адаптивный режим отложен в итоговом пакете. Месячный фильтр допустим как пилот, но не закрывает это требование.',
  'resolution':'Сохранить обязательный модуль. До масштабного сравнения провести проверку осуществимости траекторного расчета: сначала историческая политика, затем ML. Упрощение политики явно описать и согласовать; границы будущих убытков не гарантировать.'},
 {'id':'R02','severity':'required_scope','title':'Вернуть сравнение с Марковицем',
  'source':'preparation_summary.md: таблица EW/K0/K1/K2/K3; Hub 3.1, разделы 2 и 6',
  'finding':'В таблице сравнений отсутствует Марковиц, хотя он входит в обязательное ядро Hub.',
  'resolution':'Оставить денежный ориентир, равные веса, исторический Kelly, ML-Kelly и Markowitz. Для сравнения целей использовать среднее и ковариацию одного и того же сценарного распределения. Пересчитать бюджет попыток.'},
 {'id':'R03','severity':'required_scope','title':'Бюджет приложения и полный цикл не сокращены студентом',
  'source':'preparation_summary.md: Срок/приложение; Hub 3.1, разделы 1-3',
  'finding':'Новая разбивка отвела приложению 4 дня вместо прежнего ориентира около 10. Фиксированный пилот также не заменяет весь модуль выбора допустимых активов.',
  'resolution':'Сохранить прежние требования и ориентир приложения. Новый план на 35 дней считать предложением для пересчета, а не принятым календарем.'},
 {'id':'R04','severity':'blocks_execution','title':'PFE: распределение VTRS вместо буквального сплита',
  'source':'package_b.md: Контрольные случаи; локальный corporate_actions.jsonl; SEC Item 2.01',
  'finding':'В локальном пилоте реально есть splits 1054:1000 от 17.11.2020. Первичный документ описывает распределение VTRS. Это проблема семантики событий, несмотря на правильную структуру файла.',
  'resolution':'Не применять 1.054 как автоматический множитель количества PFE. Сопоставить корректировки цен, entitlement, даты и отдельную позицию VTRS/дробную выплату. До реконструкции не запускать учет реальных количеств на этом событии.'},
 {'id':'R05','severity':'blocks_execution','title':'AAPL: база цены, количества и дивиденда должна совпадать',
  'source':'package_b.md: Apple; локальные цены и события; Apple dividend history',
  'finding':'В нашем пилоте дивиденд 07.08.2020 равен 0.205, тогда как Apple публикует фактическую выплату 0.82. Это согласуется с нормировкой на последующий сплит 4:1, а не доказывает ошибку суммы. Колонки Close и Adj Close сами по себе не определяют исполнимую историческую цену.',
  'resolution':'Зафиксировать базу единиц. Не сочетать скорректированный ряд с повторным изменением количества и выплатами в иной базе. Record date не объявлять ex-date. Проверку из пакета о 0.2100 не переносить на наши файлы: у нас 0.205.'},
 {'id':'R06','severity':'scope_of_evidence','title':'Уточнить фразу о непроверенных файлах',
  'source':'Все входящие пакеты: статус локальных данных',
  'finding':'Удаленные чаты не видели локальных файлов. В проекте уже есть проверка структуры, целостности, частичная сверка цен и диагностические расчеты. Полный учет корпоративных событий не проверен.',
  'resolution':'Сохранять обе области вывода: базовые проверки выполнены, готовность к исполнимому бэктесту пока не установлена. Сегодня повторно сверены 6 файлов по manifest.'},
 {'id':'R07','severity':'proposal','title':'WHS не тождественна EWMA или оценке неопределенности',
  'source':'package_a.md: C2; preparation_summary.md: K2',
  'finding':'Экспоненциальные вероятности исторических месячных сценариев описывают weighted historical simulation. Нормировка сохраняет арифметические средние, но меняет log-средние и другие свойства распределения.',
  'resolution':'Хранить WHS отдельным кандидатом. Не называть ее заменой Ledoit-Wolf/EWMA/DCC или изолированным изменением только ковариации. Проверять численно моменты и интерпретацию каждого сравнения.'},
 {'id':'R08','severity':'proposal','title':'Порог оборота 5% не является правилом неопределенности',
  'source':'preparation_summary.md: K3',
  'finding':'K3 отменяет небольшие сделки по валовому обороту. Это отдельное базовое правило; оно не оценивает неопределенность ожидаемой выгоды. 5% оборота отличается от пяти процентных пунктов отклонения веса.',
  'resolution':'Оставить вариант как несогласованный контроль. Не заменять им ранее предложенный исследовательский вклад и не фиксировать 5% без разработки.'},
 {'id':'R09','severity':'proposal','title':'Сетка масштабов ограничивает поиск',
  'source':'preparation_summary.md: Kelly/VaR',
  'finding':'Пять масштабов одной Kelly-цели и текущие позиции не исчерпывают допустимые портфели. При запрете торговли отдельной бумагой или лимите риска подход может не найти допустимую перестановку.',
  'resolution':'Называть его поиском по кандидатам. Различать отсутствие допустимого кандидата и недопустимость всей математической задачи; ошибка или остановка должны сохраняться в журнале.'},
 {'id':'R10','severity':'proposal','title':'29 прогонов и численные критерии еще не утверждены',
  'source':'preparation_summary.md: Бюджет, Неопределенность',
  'finding':'10 б.п., лимиты 10/15%, VaR 95%, период затухания 24 месяца, порог эффекта 0.001 и 29 прогонов предложены ИИ. Возврат Markowitz и годового модуля меняет объем работ.',
  'resolution':'Хранить числа как входящий черновик. 47 полных финальных интервалов дают ограниченную точность; заранее описать неполный последний интервал и все сравнения. Бутстрэп не увеличивает число наблюдавшихся кризисов.'},
 {'id':'R11','severity':'new_source','title':'Исторические составы S&P 500 получены, полнота не доказана',
  'source':'package_b.md; fja05680/sp500; локальная копия CSV',
  'finding':'Файл с 1262 интервалами реально получен. Это история состава индекса, не ценовая панель всего рынка и не готовые постоянные идентификаторы.',
  'resolution':'Использовать как кандидат для расширения. Проверить объявления, даты действия, смены тикеров и выбывшие цены; указать авторские ограничения реконструкции.'},
 {'id':'R12','severity':'research_status','title':'Библиографию импортировать с происхождением',
  'source':'Разделы источников пакетов A/B/C',
  'finding':'Заявления других чатов о прочитанных разделах не равны текущей независимой проверке. Наличие публикации IEEE 2026 и большинство новых теорем здесь не проверялись.',
  'resolution':'Сохранить ссылки и заявленную глубину чтения. Отдельно отметить четыре источника, проверенные в этой сессии. Новизна, прибыльность и контрольные точки G1-G4 не подтверждены.'}
]
review={'id':f'package-review-{DATE}','status':'Пакеты приняты как исходные предложения; финальный протокол и научный вклад не утверждены',
        'inputs':archived,'findings':findings,'evidence':f'{DATE}_package_evidence.json',
        'accepted_as_working_material':['совместный логарифм капитала портфеля','самофинансирование и затраты от дрейфовавших позиций','требование на дивиденд отдельно от доступных денег','прошлые завершенные метки и групповое разделение по датам','исторический и Ridge-прогноз при общей процедуре сценариев','учет неудачных попыток и явные ограничения финальной оценки'],
        'next_actions':['Проверить единицы и события AAPL/PFE на небольших ручных случаях','Согласовать совместимую политику и модель годового VaR и измерить цену расчета','Уточнить протокол сравнений с сохранением Markowitz, денежных и равновесовых ориентиров','После этого выбрать малую сетку, бюджет попыток и правило вывода до запуска стратегий'],
        'no_actions_claimed':['Нет обучения моделей или оценки стратегий','Нет утверждения новых параметров студентом','Нет отправки записки руководителю','Исходный Hub и файлы sources не изменены']}
dump(REVIEW/f'{DATE}_package_review.json',review)

refs=[]
verified_urls={x['url'] for x in evidence['primary_checks']}
for name,_ in sources:
    text=(RECEIVED/name).read_text(encoding='utf8')
    for n,line in enumerate(text.splitlines(),1):
        for m in re.finditer(r'\[([^\]]+)\]\((https?://[^\s]+?)\)',line):
            refs.append({'received_from':name,'line':n,'label':m.group(1),'url_as_received':m.group(2),
                         'received_context':line,'status':'source checked in this review; see evidence for scope' if m.group(2) in verified_urls else 'reported by another chat; not independently read in this review'})
dump(R/f'literature_handoff_{DATE}.json',{'date':DATE,'references':refs,'note':'Preserved source-specific reading claims, not proof of reading by the integrating reviewer.'})

p=read(R/'protocol_draft.json');prior_id=p['id'];prior_path=REVIEW/'protocol_before_2026-11-13_review.json'
if not prior_path.exists():dump(prior_path,p)
p['id']='protocol-draft-2026-11-13-r5'
p['status']='Получены и проверены пакеты A/B и сводка C; обязательный контур сохранен, методы и параметры не утверждены'
p['received_package_review']={'review':'reviews/2026-11-13_package_review.json','sources':'received/2026-11-13/manifest.json','supersedes_protocol':prior_id if prior_id!='protocol-draft-2026-11-13-r5' else read(prior_path)['id'],'student_approval':False}
p['optimization_proposal']['baseline']='Markowitz получает среднее и ковариацию того же совместного сценарного распределения, что Kelly, с теми же датами, ограничениями и затратами. Если применяется shrinkage, преобразование сценариев и сверка моментов должны быть общими.'
p['execution_readiness']='Не готов к запуску учета реальных количеств: сначала согласовать единицы цен/количеств/выплат и реконструировать PFE/VTRS. Базовые проверки структуры и целостности выполнены.'
p['received_candidate_plan']={'status':'Входящий черновик, не замена согласованных требований','variants':['K0: исторический прогноз','K1: Ridge при том же банке сценариев','K2: WHS с отдельной нормировкой арифметических средних','K3: фильтр небольшого оборота'],
    'proposal_only_values':{'one_way_cost_bps':10,'cost_sensitivity_bps':[0,25],'monthly_var_alpha':0.95,'monthly_loss_limit':0.10,'loss_limit_sensitivity':0.15,'whs_half_life_months':24,'turnover_filter':0.05,'ridge_mse_penalty':[0.01,0.1,1.0],'practical_log_effect_per_month':0.001,'portfolio_runs':29},
    'scope_corrections':['Месячный VaR не закрывает годовой пользовательский модуль','Markowitz сохраняется в обязательных сравнениях','Около 10 дней на приложение остается прежним ориентиром','Число запусков и параметры нужно пересчитать после восстановления обязательного объема']}
for item in ['семантика PFE/VTRS и согласованная база единиц AAPL до количественного бэктеста','проверка осуществимости годового VaR с будущими решениями и измерение времени расчета']:
    if item not in p['not_yet_done']:p['not_yet_done'].append(item)
dump(R/'protocol_draft.json',p)
experiment=read(R/'first_stock_experiment.json')
experiment['latest_protocol_review']='reviews/2026-11-13_package_review.json'
for item in ['не применять PFE 1054:1000 как буквальный сплит без проверки распределения VTRS','согласовать базу единиц AAPL: provider OHLC/дивиденды/количество акций','сохранить Markowitz и отдельно проверить осуществимость годового VaR']:
    if item not in experiment['before_strategy_run']:experiment['before_strategy_run'].append(item)
dump(R/'first_stock_experiment.json',experiment)
catalog=read(R/'data_catalog.json');catalog['received_package_review']='reviews/2026-11-13_package_review.json';catalog['event_semantics_warning']='Локальные AAPL/PFE проверены точечно: согласовать базу сплитов и дивидендов; PFE 1054:1000 не применять как обычный сплит. См. reviews/2026-11-13_package_evidence.json.';catalog['historical_sp500_candidate']={'path':'../.research_work/sp500_intervals_received.csv','rows':1262,'status':'Получен CSV; полнота, постоянные ID и историческая доступность не установлены'};dump(R/'data_catalog.json',catalog)

def esc(s):return html.escape(str(s))
def table(head,rows):return '<div class="table-wrap"><table><thead><tr>'+''.join('<th>'+x+'</th>' for x in head)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+str(x)+'</td>' for x in row)+'</tr>' for row in rows)+'</tbody></table></div>'
def section(title,body,id=None):return '<section'+(' id="'+id+'"' if id else '')+'><h2>'+title+'</h2>'+body+'</section>'
body=['<header><p class="eyebrow">ВКР · проверка результатов обычных чатов · 13 ноября 2026</p><h1>Проверка пакетов A, B и итогового протокола</h1><p class="lead">Материалы дают рабочую основу для следующего этапа. Они приняты как предложения с источниками; готовность к запуску стратегий и согласование научного вклада еще не установлены.</p></header>']
body.append(section('Что сохраняем из результатов','<p>Совместный Kelly, сравнение исторического прогноза и Ridge, комиссии от фактических сделок, денежные требования по дивидендам, временная доступность меток и явный статус приближений полезны для нашего протокола. Формулы и численные параметры остаются черновиком.</p><p>Сохранены точные копии трех входящих файлов и их контрольные суммы. Обозначения [Ф] во входящих материалах отражают проверки соответствующего чата. В этой сессии отдельно сверены локальные события, целостность шести файлов пилота, первичные документы Apple/Pfizer, интервалы S&amp;P 500 и выбранные места статьи Hsieh-Yu.</p>'))
body.append(section('Три изменения объема, которые не принимаем автоматически',table(['В итоговом пакете','Требование проекта','Действие'],[
 ['Годовые адаптивные траектории отложены; основной VaR месячный','Пользователь задает горизонт, в том числе год; отдельный модуль обязателен','Месячный режим допустим для пилота. Годовую политику и цену ее расчета проверить до масштабных экспериментов.'],
 ['Сравнения EW/K0/K1/K2/K3 без Markowitz','Hub сохраняет Kelly, Markowitz, равные веса и денежный ориентир','Вернуть Markowitz с моментами того же распределения и пересчитать бюджет прогонов.'],
 ['На приложение выделено 4 дня','Ранее обсуждалось около 10 дней внутри общего бюджета 30-40','Новый календарь на 35 дней является предложением, а не согласованным сокращением приложения.']
 ])+'<p>Фиксированный пилот из 12 акций полезен для условного сравнения. Он не становится полной исторической совокупностью и не закрывает весь модуль выбора допустимых активов.</p>'))
body.append(section('Главная проверка перед бэктестом: цены и события','<p><b>Pfizer.</b> В нашем corporate_actions.jsonl есть splits 1054:1000 от 17.11.2020. В <a href="https://www.sec.gov/Archives/edgar/data/78003/000119312520298356/d72492d8k.htm">документе SEC, Item 2.01</a> описана выдача около 0,124079 акции Viatris на акцию Pfizer. Из этого нельзя автоматически делать 1,054 акции PFE. Для 1000 PFE отдельное право на 124,079 VTRS отличается от 1054 PFE. Нужно восстановить даты, дробные выплаты и ценовую корректировку.</p><p><b>Apple.</b> Локальная запись дивиденда 07.08.2020 равна 0,205, а <a href="https://investor.apple.com/dividend-history/">Apple публикует</a> августовскую выплату 0,82 и сплит 4:1. Соотношение согласуется с корректировкой на последующий сплит. Это различие единиц, которое надо проверить; оно не доказывает ошибку поставщика. В таблице Apple указаны Record и Payable, а не Ex-date. Утверждение пакета B про 0,2100 относится к его внешней проверке, а не к нашему значению 0,205.</p><p>Имена Close и Adj Close не гарантируют, что первое является исторической номинальной ценой исполнения. Предупреждение уже было в паспорте пилота; новые примеры превращают его в конкретную проверку до учета реальных количеств.</p>'+table(['Ручной пример','Согласованный учет','Ошибка'],[
 ['Уже скорректированная цена 25 до и после сплита, количество 10','В этих единицах NAV остается 250','Повторное умножение количества на 4 дает 1000 и создает фиктивный прирост.'],
 ['Одна акция: цена 100 → 99, право на дивиденд 1','На ex-date NAV = 99 + требование 1; на pay-date требование переходит в деньги','Нельзя потратить требование до выплаты или признать повторный доход при переводе его в деньги.']
 ])+'<p>Оба примера арифметически проверены. Это проверка конвенций, а не запуск портфельной стратегии. Исходные рыночные файлы не изменены.</p>','events'))
body.append(section('Сценарии и правило торговли: важные различия',table(['Элемент пакета','Как интерпретируем'],[
 ['K0 против K1','Разумный главный контраст при общей процедуре построения совместных сценариев. Исторические центрированные доходности не следует автоматически называть откалиброванными ошибками Ridge.'],
 ['K2: вероятности исторических месяцев с полураспадом 24 месяца','Кандидат WHS. Это не полная дневная EWMA и не оценка неопределенности параметров. Сохранение арифметических средних не сохраняет log-средние или все свойства риска.'],
 ['K3: не торговать при обороте меньше 5%','Порог по сумме покупок и продаж, не пять процентных пунктов отклонения веса и не фильтр неопределенности. 5% еще не выбраны.'],
 ['Пять масштабов Kelly-цели и текущий портфель','Ограниченный поиск. Отсутствие допустимого кандидата не доказывает отсутствие допустимого портфеля вне сетки.'],
 ['29 прогонов, 10 б.п., VaR 95%, практический порог 0,001','Предложения другого чата. Бюджет требует пересчета после возврата обязательных сравнений и годового модуля.']
 ])+'<p>Схема затрат от изменений дрейфовавших позиций соответствует нашей задаче. В <a href="https://arxiv.org/html/2410.23536v1">Hsieh-Yu v1, §2.2</a> показан расход TC(u) от вложений; эту формулу нельзя без изменений выдать за расходы от перехода между позициями. В эмпирическом разделе отбор основан на составе конца 2022 года, хотя период включает сам 2022 год. Это требует собственной проверки дизайна, а не копирования опубликованной схемы.</p>'))
body.append(section('Данные и достоверность выводов','<p>Сегодня повторно сверены контрольные суммы шести файлов пилота; ценовая таблица содержит 57360 строк по 12 акциям. Это подтверждает целостность снимка и не делает все корпоративные события проверенными. Фраза других чатов «локальные файлы не проверены» относится к их доступу и не отменяет наших прежних проверок структуры и частичной сверки цен.</p><p>Из <a href="https://github.com/fja05680/sp500/blob/master/sp500_ticker_start_end.csv">fja05680/sp500</a> получены 1262 интервала состава. Это полезный новый источник. Нужны проверка постоянных идентификаторов, дат объявлений/действия и цен выбывших бумаг. Автор README описывает ограничения реконструкции; наличие CSV не доказывает полноту или доступность этого знания в прошлом.</p><p>47 полных финальных месячных интервалов дают ограниченную точность. При VaR 95% это около 2,35 ожидаемого превышения, если модель верна и предпосылки выполняются; сильную валидацию хвоста такой объем не обеспечивает. Две тысячи бутстрэп-повторов не создают новые наблюдавшиеся рыночные кризисы. Границы последнего неполного интервала, чувствительности и все попытки фиксируются до результатов.</p>'))
body.append(section('Следующие действия', '<ol><li><b>Учет:</b> согласовать единицы цен, количеств и выплат; проверить AAPL/PFE и отдельную позицию VTRS. На этом шаге не подбирать торговую стратегию.</li><li><b>Риск:</b> выбрать на бумаге совместимую политику и модель годового VaR, затем измерить время малого расчета с историческим прогнозом. Месячный режим можно проверить отдельно.</li><li><b>Сравнения:</b> сохранить денежный ориентир, равные веса, исторический Kelly, ML-Kelly и Markowitz на сопоставимых входах.</li><li><b>Заморозка:</b> после этих проверок определить малую сетку, бюджет попыток, критерий полезности и статус финального периода. Числа из итогового пакета пока не приняты.</li></ol><p>Новизна не установлена. Идеи конкретных конфигураций и численные параметры предложены ИИ; направление исследования и необходимые решения студента сохраняются отдельно. G1 и следующие контрольные точки этим обзором не закрыты.</p>'))
body.append(section('Архив и проверяемые материалы','<ul><li><a href="research/received/2026-11-13/manifest.json">Оригиналы и контрольные суммы трех переданных материалов</a></li><li><a href="research/reviews/2026-11-13_package_review.json">Двенадцать замечаний и решения по интеграции</a></li><li><a href="research/reviews/2026-11-13_package_evidence.json">Локальные события, проверки и точные границы чтения источников</a></li><li><a href="research/literature_handoff_2026-11-13.json">Ссылки из пакетов с происхождением и заявленной глубиной чтения</a></li><li><a href="research/protocol_draft.json">Черновик протокола r5</a></li><li><a href="research/first_stock_experiment.json">Первый эксперимент: условия допуска к запуску</a></li></ul><p>Ссылки и заявления о чтении перенесены с происхождением. Большинство новых работ, публикация IEEE 2026, истинность теорем и полный код методов в этой сессии не проверялись.</p>'))
css='''body{margin:0;background:#f4f6f5;color:#20343a;font:16px/1.65 system-ui,sans-serif}main{max-width:1120px;margin:auto;padding:36px 26px 70px}header{padding:35px;background:#113e48;color:white;border-radius:14px}h1{font-size:34px;line-height:1.2;margin:8px 0 20px}h2{font-size:25px;color:#143f49;margin:0 0 18px}section{background:white;border:1px solid #dce4e3;padding:28px;margin-top:22px;border-radius:12px}a{color:#096778;text-underline-offset:3px}.eyebrow{text-transform:uppercase;font-size:12px;letter-spacing:1px}.lead{font-size:19px}.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:14px;line-height:1.55}th,td{text-align:left;vertical-align:top;padding:12px;border-bottom:1px solid #dde5e5}th{background:#e9f1f1}li{margin:9px 0}@media(max-width:650px){main{padding:16px 12px}header,section{padding:19px}h1{font-size:27px}h2{font-size:22px}table{min-width:620px}}'''
report=ROOT/'VKR_packages_review_2026-11-13.html'
page='<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ВКР: проверка пакетов A/B/C</title><style>'+css+'</style></head><body><main>'+''.join(body)+'</main></body></html>'
report.write_text(page.replace('ё','е').replace('Ё','Е').replace('—','-').replace('–','-'),encoding='utf8')
readme=ROOT/'README.md';text=readme.read_text(encoding='utf8');addition='\nПоследняя интеграция: [проверка пакетов A/B и итогового протокола от 13 ноября](VKR_packages_review_2026-11-13.html). Исходные ответы сохранены, требования годового VaR и сравнения с Марковицем сохранены. Перед учетом реальных количеств требуется точечная проверка событий AAPL/PFE; численные параметры из внешних чатов не утверждены.\n'
if 'VKR_packages_review_2026-11-13.html' not in text:readme.write_text(text+addition,encoding='utf8')
j=R/'journal.jsonl';ids={json.loads(x)['id'] for x in j.read_text(encoding='utf8').splitlines() if x.strip()}
new=[{'id':'PKG001','date':DATE,'kind':'ПОЛУЧЕНО','topic':'результаты обычных чатов A/B/C','fact':'Три материала сохранены без изменения, с исходными путями и SHA-256. Это предложения и сообщения о проверках других чатов, не утверждение студентом.','evidence':'received/2026-11-13/manifest.json'},
     {'id':'PKG002','date':DATE,'kind':'ВЫПОЛНЕННАЯ ПРОВЕРКА','topic':'проверка пакетов и локальных событий','fact':'Сверены 6 файлов пилота; подтверждены локальные AAPL 0.205 и PFE splits 1054:1000, прочитаны соответствующие документы Apple/SEC. Получены 1262 интервала S&P 500. Стратегии не запускались.','evidence':'reviews/2026-11-13_package_evidence.json'},
     {'id':'PKG003','date':DATE,'kind':'РЕЗУЛЬТАТ РЕВЬЮ','topic':'сохранение требований и статусов','fact':'Годовой VaR, Markowitz и прежний ориентир около 10 дней на приложение не заменены входящим сокращением. Численные параметры, WHS и фильтр оборота остаются предложениями. Условия допуска к эксперименту уточнены.','evidence':'reviews/2026-11-13_package_review.json','status':'G1 не закрыт; научный вклад и финальный протокол не утверждены'}]
with j.open('a',encoding='utf8') as f:
    for row in new:
        if row['id'] not in ids:f.write(json.dumps(row,ensure_ascii=False)+'\n')
print(json.dumps({'archived_sources':len(archived),'pilot_hashes_checked':len(integrity),'findings':len(findings),'imported_reference_entries':len(refs),'protocol':p['id'],'report':str(report)},ensure_ascii=True))
