"""Автономная ведомость. В браузере только выбор уже рассчитанных строк"""

import json
from html import escape


def table(panel):
    heads = "".join("<th>" + escape(x) + "</th>" for x in panel["columns"])
    body = "".join(
        "<tr>" + "".join("<td>" + escape(x) + "</td>" for x in r) + "</tr>"
        for r in panel["rows"]
    )
    return f"""<article><h3>{escape(panel["title"])}</h3><p>{escape(panel["answer"])}</p>
    <div class="scroll" tabindex="0"><table><thead><tr>{heads}</tr></thead><tbody>{body}</tbody></table></div>
    <p class="note">{escape(panel["note"])}</p></article>"""


def render(data, book, bp, buffer):
    def options(values, initial):
        return "".join(
            f'<option value="{k}"{" selected" if k == initial else ""}>{v}</option>'
            for k, v in values.items()
        )

    payload = json.dumps(
        {k: data[k] for k in ("summary", "pairs", "rows")}, separators=(",", ":")
    ).replace("<", r"\u003c")
    first, cash, pair, demo, market = map(table, data["panels"])
    return (
        HEAD
        + f"""
    <section id="account"><div class="tag">01 / Счет США в целых акциях</div><h2>Хватит ли денег на следующую покупку?</h2>
    <p>31.12.2019 - 30.12.2020. По 12 решений от 100 000 USD. С 12 июня часть пути сценарная</p>
    <div class="controls">
    <label>Портфель<select id="book">{options(dict(H="H / Келли, история", B="B / Келли, бустинг", M="M / Марковиц"), book)}</select></label>
    <label>Ухудшение цены сделки<select id="bp">{options({n: f"{n} б.п. " + f"({n / 100:.2f}%)".replace(".", ",") for n in sorted(set(r["bp"] for r in data["summary"]))}, bp)}</select></label>
    </div>
    <div id="kpi" aria-live="polite"></div>
    <div class="scroll" tabindex="0"><table><thead><tr><th>Сигнал</th><th>Деньги до резерва</th><th>Резерв покупок</th><th>Удорожание покупок</th><th>Потеря выручки</th><th>Остаток</th><th>Мин. акций</th></tr></thead><tbody id="grid"></tbody></table></div>
    <p class="note">Все суммы в USD. Из остатка после резерва вычтены накопленные расходы по прошлым сделкам с учетом дат расчетов. Минимум акций показывает, сколько покупаемых акций пришлось бы убрать на одной дате. Заявки и следующая дата при этом не пересчитывались</p>
    <div class="compare"><h3>Сравнение с другими портфелями</h3>
    <label>Отдельный запас только для сравнения пар<select id="buf">{options({n: f"{n * 10} USD ({n} б.п. капитала)" for n in (0, 10, 25, 50, 100)}, buffer)}</select></label>
    <div id="pairs" aria-live="polite"></div>
    <p class="note">Вычитаем вторую книгу из первой. Диапазон годовой разницы учитывает только изменение цен в пределах лимитов при прежних количествах. Денег должно хватить на все подачи обеих книг. Дополнительный запас не приносит дохода и не входит в капитал</p></div>
    <h2>Как читать результат на примере B</h2><p>Далее показаны фиксированные примеры. Выбранные выше параметры на них не влияют</p>
    {first}{cash}{pair}</section>
    <section id="test"><div class="tag">02 / Учебный счет TEST</div><h2>Ответ на покупку и стоимость счета</h2><p>Вымышленные данные, 1 000 USD. Продажи сохранены, меняются только ответы на покупки</p>{demo}</section>
    <section id="tape"><div class="tag">03 / Снимки Nasdaq</div><h2>Цена прихода и цена решения</h2><p>21 июня 2012 года. AMZN, INTC и MSFT. Из 2 592 вариантов в 28 нет исполнения и в 251 результат неизвестен. Остальные 2 313 включают 288 частичных ответов</p>{market}
    <p>Приход виден только после отправки. Проверка расходов от прихода пропускает движение цены от сигнала и комиссию. Эти снимки не использовались для исполнения заявок на счете 2020 года</p></section>
    <footer>Исследование США / R210 &nbsp; <a href="#top">В начало</a></footer>
    </main><script>const db={payload};"""
        + SCRIPT
    )


HEAD = """<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Цена исполнения и запас денег | США</title><style>
*{box-sizing:border-box}body{margin:0;color:#142f3e;background:#f3f5f5;font:16px/1.48 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}main{max-width:1070px;margin:auto;padding:28px 22px 60px}header{background:#112e40;color:#fff;padding:32px 38px;border-radius:20px}a{color:inherit;text-underline-offset:4px}nav{display:flex;flex-wrap:wrap;gap:12px 24px;font-size:15px}h1,h2,h3{line-height:1.15;letter-spacing:-.03em}h1{font-size:clamp(29px,4vw,47px);margin:12px 0 22px}h2{font-size:clamp(24px,3vw,31px);margin:12px 0}h3{font-size:22px;margin-top:8px}p{margin:12px 0 18px;max-width:890px}.tag{font-size:13px;font-weight:700;letter-spacing:.085em;text-transform:uppercase;color:#136b63}header .tag{color:#8de2cf}section{margin:18px 0 26px;background:#fff;border:1px solid #dfe6e9;border-radius:20px;padding:32px 38px}.controls,#kpi{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}label,.note,footer{font-size:14px;color:#425969}select{display:block;width:100%;max-width:430px;color:#122f40;font-weight:600;font-family:inherit;font-size:16px;background:#fff;border:1px solid #78909a;padding:10px;border-radius:9px;margin:6px 0}#kpi{grid-template-columns:1fr 1.15fr 1fr;margin:18px 0}#kpi div,.compare{background:#e8f5f0;padding:16px;border-radius:12px;font-size:14px}#kpi strong{display:block;font-size:clamp(22px,3vw,31px);font-variant-numeric:tabular-nums;color:#09675d}.compare{background:#f2f6fa;font-size:16px;margin:24px 0 36px}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:14px}th,td{text-align:right;border-bottom:1px solid #dbe3e5;padding:10px 8px}th{background:#f3f5f5;font-size:13px;color:#3b5360}td{white-space:nowrap}th:first-child,td:first-child{text-align:left}tr.bad{background:#fff2e8;color:#8e3108}.bad td:nth-last-child(-n+2){font-weight:700}article{padding:18px 0;border-top:1px solid #dbe3e5}#pairs p{margin:12px 0}.note{margin-bottom:10px}
@media(max-width:620px){main{padding:10px}section,header{padding:20px 14px}.controls{grid-template-columns:1fr}#kpi{grid-template-columns:1fr 1fr;gap:6px}#kpi div{padding:10px}#kpi div:nth-child(2){grid-column:span 2;grid-row:1}th,td{font-size:13px}th:first-child,td:first-child{position:sticky;left:0;background:#f3f5f5}.bad td:first-child{background:#fff2e8}}
@media print{main,section,header{padding:0;border:none;color:#142f3e}section{break-before:page}#account{break-before:auto}article,.compare{break-inside:avoid}nav,footer{display:none}th,td{font-size:10px;padding:4px}.scroll{overflow:visible}}
</style></head>
<body><main id="top"><header><div class="tag">ВКР / Управление портфелем</div><h1>Цена исполнения и запас денег</h1>
<nav><a href="#account">Счет США</a><a href="#test">Учебный пример</a><a href="#tape">Стакан Nasdaq</a></nav></header>
<noscript>Для выбора параметров включите JavaScript. Фиксированные таблицы доступны ниже</noscript>"""

SCRIPT = r"""
const el=id=>document.getElementById(id);
const fmt=x=>(x/1e6).toLocaleString('ru-RU',{minimumFractionDigits:2,maximumFractionDigits:2});
const date=x=>x.split('-').reverse().join('.');
function show(){
 const b=el('book').value,l=+el('bp').value,e=+el('buf').value;
 const valid=r=>r.book===b&&r.bp===l;
 const s=db.summary.find(valid);
 const stats=[[s.short+' из 12','Сигналов с дефицитом'],[fmt(Math.ceil(s.required/10000)*10000)+' USD','Нужно дополнительно, до цента вверх'],[date(s.critical),'Наименьший остаток']];
 el('kpi').innerHTML=stats.map(([v,k])=>'<div><strong>'+v+'</strong>'+k+'</div>').join('');
 const rows=db.rows.filter(valid);
 el('grid').innerHTML=rows.map(r=>'<tr class="'+(r.deficit?'bad':'')+'">'+[date(r.signal),fmt(r.cash),fmt(r.reserve),fmt(r.buy),fmt(r.sale),fmt(r.remaining),r.minimum??'Мало всех'].map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('');
 el('pairs').innerHTML=db.pairs.filter(p=>p.bp===l&&p.buffer_bp===e&&p.pair.split('-').includes(b)).map(p=>'<p><b>'+p.pair+'</b> от '+fmt(p.low)+' до '+fmt(p.high)+' USD. '+(p.funded?'Денег хватает':'Возможен дефицит')+'. '+(p.sign?'Знак сохраняется':'Знак не гарантирован')+'</p>').join('');
}
document.querySelectorAll('select').forEach(x=>x.onchange=show);
show();
</script></body></html>
"""
