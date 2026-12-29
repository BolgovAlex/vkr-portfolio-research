"use strict";

const data = JSON.parse(document.getElementById("r99-data").textContent);
const by = id => document.getElementById(id);
const colors = { H: "#245ca2", B: "#097659", M: "#a34a20" };
const labels = {
  EQUAL: "EQUAL - минимум", BELOW: "BELOW - минус 1 USD",
  FULL: "FULL - полная глубина", LEFT: "LEFT - минимум покупок", BOTTOM: "BOTTOM - минимум продаж"
};
const n2 = new Intl.NumberFormat("ru-RU", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const n3 = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 3});
const integer = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 0});
const months = new Intl.DateTimeFormat("ru-RU", {month:"short", timeZone:"UTC"});
const nil = "н/д";
const ns = "http://www.w3.org/2000/svg";
const text = (id, value) => { by(id).textContent = value; };
const date = value => value ? value.split("-").reverse().join(".") : nil;
const usd = value => value == null ? nil : n2.format(value / 1e6) + " USD";
function ratio(value) {
  const [num, den = "1"] = value.split("/");
  return n3.format(100 * Number(num) / Number(den)) + "%";
}

function issue(item, precise = true) {
  const name = {
    NO_SHARE: "глубины не хватает на одну акцию", LIMIT: "цена последней акции вышла за лимит",
    NONPOSITIVE_PRICE: "цена последней акции неположительна", MISSING_FILL: "данные исполнения UNKNOWN",
    MISSING_LIMIT: "лимит UNKNOWN", CASH_UNCONFIRMED: "доступность кассы UNKNOWN",
    SALE_ALLOCATION_UNKNOWN: "распределение выручки UNKNOWN", MISSING_BALANCE: "остаток UNKNOWN",
    PRICE_CONFLICT: "исходные цены расходятся"
  };
  if (item.code === "RESERVE") {
    return item.model + " - на сигнале не хватает " + n3.format(-item.slack_micro / 1e6) + " USD";
  }
  const side = item.side === "BUY" ? "покупка" : "продажа";
  let suffix = "";
  if (precise && item.security_id) {
    suffix = " (" + side + ", " + item.security_id + ")";
    if (item.code === "NO_SHARE") suffix += ", цена " + n2.format(item.price_cents / 100) + " USD за акцию";
    if (item.code === "LIMIT") suffix += ", " + n2.format(item.worst_cents / 100) +
      " USD при лимите " + n2.format(item.limit_cents / 100) + " USD";
  }
  return item.model + " - " + (name[item.code] || item.code) + suffix;
}

function declines(values) {
  let peak = values[0];
  return values.map(value => {
    peak = Math.max(peak, value);
    return 100 * (value - peak) / peak;
  });
}

function limits() {
  let min = Infinity, max = 0, depression = 0;
  for (const year of data.years) {
    for (const scenario of Object.values(data.display[year].cases)) {
      for (const model of data.models) {
        const points = scenario.curves[model];
        for (const col of [0, 1]) {
          const values = points.map(row => row[col]);
          for (const value of values) {
            min = Math.min(min, value / 1e6);
            max = Math.max(max, value / 1e6);
          }
          for (const depth of declines(values)) depression = Math.min(depression, depth);
        }
      }
    }
  }
  if (!Number.isFinite(min) || min === max) { min = 95000; max = 105000; }
  return {
    nav: [Math.floor(min / 5000) * 5000, Math.ceil(max / 5000) * 5000, 5000],
    dd: [Math.min(-3, Math.floor(depression / 3) * 3), 0, 3]
  };
}
const axes = limits();

function svg(tag, attrs, value = null) {
  const item = document.createElementNS(ns, tag);
  for (const [k,v] of Object.entries(attrs)) item.setAttribute(k, v);
  if (value != null) item.textContent = value;
  return item;
}

function plot(id, reference, scenario) {
  const graph = by(id), width = Math.max(228, graph.clientWidth), height = 220;
  const left = id === "nav" ? 61 : 42, right = width-12, bottom = height-29;
  const days = reference.dates.map(day => Date.parse(day));
  const x = t => left+(t-days[0])*(right-left)/(days.at(-1)-days[0]);
  const [min,max,step] = axes[id];
  const y = v => 8+(max-v)*(bottom-8)/(max-min);
  const items = [];
  graph.setAttribute("viewBox", [0,0,width,height].join(" "));
  graph.setAttribute("aria-label", (id === "dd" ? "Просадка" : "Капитал") + " - " +
    (scenario.transitions ? "общий отрезок по " + date(scenario.through) : "общих переходов нет"));
  if (scenario.transitions < scenario.total_transitions) {
    const cut = scenario.through ? x(Date.parse(scenario.through)) : left;
    items.push(svg("rect",{x:cut,y:8,width:right-cut,height:bottom-8,fill:"#e8eef0"}));
    if (scenario.first_block) {
      const first=x(Date.parse(scenario.first_block));
      items.push(svg("line",{x1:first,x2:first,y1:8,y2:bottom,stroke:"#617982","stroke-dasharray":"3 3"}));
    }
  }
  for (let v=min; v<=max; v+=step) {
    items.push(svg("line",{x1:left,x2:right,y1:y(v),y2:y(v),stroke:"#dce6e9"}));
    items.push(svg("text",{x:left-6,y:y(v)+4,"text-anchor":"end"},integer.format(v)+(id==="dd"?"%":"")));
  }
  const count = width < 360 ? 4 : width < 550 ? 3 : 2;
  for(let m=0;m<12;m+=count) {
    const t=Date.UTC(Number(scenario.year),m,1);
    items.push(svg("text",{x:x(t),y:bottom+18,"text-anchor":m===0?"start":"middle"},months.format(t).replace(".","")));
  }
  items.push(svg("text",{x:right,y:bottom+18,"text-anchor":"end"},"31.12"));
  if (scenario.transitions) {
    for (const model of data.models) {
      for (const [col, style] of [[0,"base"],[1,"adjusted"]]) {
        const column = scenario.curves[model].map(row => row[col]);
        const values = id==="dd" ? declines(column) : column.map(v=>v/1e6);
        const d=values.map((v,i)=>(i?"L ":"M ")+x(days[i]).toFixed(2)+" "+y(v).toFixed(2)).join(" ");
        items.push(svg("path",{d,stroke:colors[model],class:style,"data-model":model}));
      }
    }
  } else {
    items.push(svg("text",{x:(left+right)/2,y:(bottom+8)/2,"text-anchor":"middle"},"Нет общих переходов"));
  }
  graph.replaceChildren(...items);
}

function cards(scenario) {
  const content = data.models.map(model=>{
    const card = document.createElement("article");
    const title = document.createElement("h3");
    const stats = document.createElement("dl");
    card.className = "card";
    card.style.setProperty("--c",colors[model]);
    title.textContent = model;
    const r = scenario.records[model];
    const fields = [
      ["NAV с поправкой",usd(r?.nav_micro)],["Исходный NAV",usd(r?.base_nav_micro)],
      ["Просадка до и после поправки",r?ratio(r.base_dd)+" / "+ratio(r.dd):nil],
      ["Расход покупки / продажи",r?n2.format(r.buy_extra_micro/1e6)+" / "+usd(r.sell_extra_micro):nil],
      ["Касса",usd(r?.cash_micro)],["Продажи к расчету",usd(r?.sales_micro)]
    ];
    for (const [heading,value] of fields) {
      const row=document.createElement("div"), key=document.createElement("dt"), val=document.createElement("dd");
      key.textContent=heading; val.textContent=value;
      row.append(key,val); stats.append(row);
    }
    card.append(title,stats);
    return card;
  });
  by("cards").replaceChildren(...content);
}

function selected() {
  const ref = data.display[by("year").value];
  return [ref,ref.cases[by("case").value]];
}

function plots() {
  const [reference,scenario]=selected();
  plot("nav",reference,scenario); plot("dd",reference,scenario);
}

function render() {
  const [ref,s]=selected();
  text("buy",integer.format(s.x)); text("sell",integer.format(s.y));
  text("length",s.transitions+" / "+s.total_transitions);
  by("bar").style.width=(100*s.transitions/s.total_transitions)+"%";
  text("through",s.through?"По "+date(s.through)+" включительно":"Нет общего закрытия");
  text("stop",s.first_block?date(s.first_block):"До конца года");
  text("why",s.reasons.length?issue(s.reasons[0],false):"Обе проверки пройдены");
  by("detail").hidden=!s.reasons.length; by("detail").open=false;
  text("detail-title","Причины остановки ("+s.reasons.length+")");
  by("reasons").replaceChildren(...s.reasons.map(reason=>{
    const entry=document.createElement("li"); entry.textContent=issue(reason); return entry;
  }));
  for (const [id,key] of [["equal","EQUAL"],["below","BELOW"]]) {
    const c=ref.cases[key];
    by(id).setAttribute("aria-pressed",String(s.case===key));
    text(id+"-note",integer.format(c.x)+" USD на сторону, "+c.transitions+" из "+c.total_transitions+" переходов");
  }
  text("series-note",s.transitions?"Единая шкала всех случаев и лет":"UNKNOWN - сравнение недоступно");
  const coverage=ref.coverage;
  text("coverage","Записи исполнения есть у "+coverage.recorded+" из "+coverage.submitted+
    " подач. Цены уровней и глубина заданы условно");
  cards(s); plots();
}

for(const year of data.years) by("year").add(new Option(year,year));
for(const key of data.cases) by("case").add(new Option(labels[key] || key+" - "+key.slice(1)+" USD на уровень",key));
by("year").value="2020";
by("case").value="BELOW";
by("year").addEventListener("change",render);
by("case").addEventListener("change",render);
by("equal").addEventListener("click",()=>{by("case").value="EQUAL";render();});
by("below").addEventListener("click",()=>{by("case").value="BELOW";render();});
new ResizeObserver(plots).observe(document.querySelector(".charts"));
render();
