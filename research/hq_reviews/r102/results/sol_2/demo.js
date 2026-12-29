"use strict";

const data = JSON.parse(document.getElementById("r102-data").textContent);
const by = id => document.getElementById(id);
const period = new Map(data.ledger.map((row, i) => [row.month, i]));
const orderRows = new Map(data.orders.map(order => [order.month + "/" + order.symbol, order]));
const months = ["Январь","Февраль","Март","Апрель","Май","Июнь","Июль","Август","Сентябрь","Октябрь","Ноябрь","Декабрь"];
const display = new Intl.NumberFormat("ru-RU", {minimumFractionDigits:2, maximumFractionDigits:6});
const money = micro => micro == null ? "н/д" : display.format(micro/1e6);
const usd = micro => micro == null ? "н/д" : money(micro) + " USD";
const shares = qty => qty > 0 ? "+" + qty : String(qty);
const lessonPrices = {"TEST_A":10, "TEST_B":20};
const colors = {"TEST_A":"var(--a)", "TEST_B":"var(--b)"};

function line(target, title, value) {
  const block = document.createElement("div"), key = document.createElement("dt"), val = document.createElement("dd");
  key.textContent=title;
  val.textContent=value;
  block.append(key,val);
  target.append(block);
}

function nextMonth(value) {
  const [year, month] = value.split("-").map(Number);
  return month===12 ? (year+1)+"-01" : year+"-"+String(month+1).padStart(2,"0");
}

function asset(row, symbol) {
  const block = document.createElement("article");
  block.className = "asset";
  block.style.setProperty("--c",colors[symbol]);
  const name = document.createElement("h3"), price=document.createElement("span");
  name.textContent=symbol;
  price.textContent=lessonPrices[symbol]+" USD за акцию";
  name.append(price);
  const journey=document.createElement("div");
  journey.className="path";
  for(const [caption,field] of [["До","old"],["Цель","target"],["После","closing"]]){
    const cell=document.createElement("div"), key=document.createElement("span"), value=document.createElement("strong");
    key.textContent=caption;
    value.textContent=row[symbol+"_"+field];
    cell.append(key,value);
    journey.append(cell);
  }
  block.append(name,journey);
  const stats=document.createElement("dl");
  stats.className="stats";
  const order=orderRows.get(row.month+"/"+symbol);
  line(stats,"Подано",order?shares(order.submitted):"Без заявки");
  line(stats,"Исполнено",order?shares(order.filled):"Без сделки");
  line(stats,"Комиссия",order?usd(order.fee_micro):usd(0));
  line(stats,"Начислены права",order?usd(order.earned_micro):usd(0));
  block.append(stats);
  return block;
}

function render(index) {
  const row = data.ledger[index];
  by("year").value = row.month.slice(0, 4);
  by("month").value = row.month.slice(5);
  by("prev").disabled=index===0;
  by("next").disabled=index===data.ledger.length-1;
  by("bar").style.width=(100*(index+1)/data.ledger.length)+"%";
  by("period").textContent=row.month+" / переход "+(index+1)+" из "+data.ledger.length;
  for(const [id,key] of [["nav","nav_micro"],["cash","cash_micro"],["sales","sales_micro"],
      ["rights","rights_micro"],["stocks","stocks_micro"]]){
    by(id).textContent=money(row[key]);
  }
  const due=by("due");
  due.hidden=!Boolean(row.sales_micro || row.rights_micro);
  if(!due.hidden){
    due.textContent="Учебный срок выплаты и расчета "+nextMonth(row.month)+
      (index===data.ledger.length-1 ? " за правой границей показа" : "");
  }
  by("assets").replaceChildren(...data.symbols.map(s=>asset(row,s)));
  const opening=by("opening"), trade=by("trade");
  opening.replaceChildren();
  trade.replaceChildren();
  for(const [label,key] of [["Касса предыдущего месяца","previous_cash_micro"],["Погашены продажи","sale_paid_micro"],
      ["Выплачены права","rights_paid_micro"],["Доступно к резервированию","opening_cash_micro"]]){
    line(opening,label,usd(row[key]));
  }
  for(const [label,key] of [["Резерв покупок по лимиту","reserve_micro"],["Оплачено покупок с комиссией","buy_paid_micro"],
      ["Выручка к расчету","sale_credited_next_micro"],["Начислены права на старый остаток","earned_micro"],
      ["Комиссия за месяц","fees_micro"]]){
    line(trade,label,usd(row[key]));
  }
}

function selection(){
  return period.get(by("year").value+"-"+by("month").value);
}

for(const year of new Set(data.ledger.map(row=>row.month.slice(0,4)))) by("year").add(new Option(year,year));
for(const [i,name] of months.entries()) by("month").add(new Option(name,String(i+1).padStart(2,"0")));
by("year").addEventListener("change",()=>render(selection()));
by("month").addEventListener("change",()=>render(selection()));
by("prev").addEventListener("click",()=>render(selection()-1));
by("next").addEventListener("click",()=>render(selection()+1));
render(data.ledger.length-1);
