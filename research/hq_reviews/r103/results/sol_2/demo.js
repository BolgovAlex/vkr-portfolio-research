"use strict";

const data = JSON.parse(document.getElementById("r103-data").textContent);
const by = id => document.getElementById(id);
const show = (id, value) => { by(id).textContent=value; };
const integer = new Intl.NumberFormat("ru-RU");
const pretty = day => day ? day.split("-").reverse().join(".") : "UNKNOWN";
const num = n => n == null ? "UNKNOWN" : integer.format(n);
const labels = {
  PAST_MEMBERSHIP_MISSING:"нет подтвержденного состава в части исторических месяцев",
  HISTORY_ENDS_MISSING:"нет подтверждения завершенного исторического месяца",
  END_NOT_BEFORE_SIGNAL:"исторический конец не предшествует сигналу",
  OUTSIDE_FULL_MASK:"прогрев выходит за календарную область полной маски",
  MASK_UNKNOWN:"граница ценовой маски UNKNOWN",
  H60_BELOW_16:"совместный пул меньше порога",
  P_BELOW_16:"меньше 16 серий с достаточной ценовой историей",
  CURRENT_P_UNKNOWN:"текущий пул P UNKNOWN",
  MEMBERSHIP_MISSING_OR_INCOMPLETE:"число текущих ключей не подтверждено"
};
const reasonField = {ready_p:"reason_p",ready_h60:"reason_h60",ready_mask:"reason_mask"};

function line(container, label, value) {
  const block=document.createElement("div"), key=document.createElement("dt"), val=document.createElement("dd");
  key.textContent=label; val.textContent=value; block.append(key,val); container.append(block);
}

function active() {
  const horizon=data.windows.find(w=>String(w.years)===by("window").value);
  return [horizon,data.months.slice(-horizon.required)];
}

function bars(scope, selected, mode) {
  const byYear=new Map();
  for(const row of scope){
    const y=row.return_month.slice(0,4);
    if(!byYear.has(y)) byYear.set(y,[]);
    byYear.get(y).push(row);
  }
  const years=Array.from(byYear.keys());
  const current=selected.return_month.slice(0,4);
  const items=[];
  for(const [year, positions] of byYear){
    const counts={yes:0,no:0,unknown:0};
    for(const row of positions) counts[row[mode]===1?"yes":row[mode]===0?"no":"unknown"]+=1;
    const bar=document.createElement("div");
    bar.className="bar"+(year===current?" current":"");
    bar.setAttribute("role","button");bar.tabIndex=0;
    bar.setAttribute("aria-label",year+" год, прошли "+counts.yes+" из "+positions.length+
      ", UNKNOWN "+counts.unknown);
    bar.title=bar.getAttribute("aria-label");
    for(const [kind,n] of Object.entries(counts)){
      if(!n) continue;
      const band=document.createElement("span");band.className=kind;band.style.height=(100*n/positions.length)+"%";
      bar.append(band);
    }
    const select=()=>{by("signal").value=positions[0].signal;render();by("signal").focus();};
    bar.addEventListener("click",select);
    bar.addEventListener("keydown",event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();select();}});
    items.push(bar);
  }
  by("bars").replaceChildren(...items);
  show("axis-start",years[0]);show("axis-middle",years[Math.floor(years.length/2)]);show("axis-end",years.at(-1));
}

function resetSignals() {
  const previous=by("signal").value;
  const [window,scope]=active();
  by("signal").replaceChildren(...scope.map(r=>new Option(pretty(r.signal),r.signal)));
  by("signal").value=scope.some(r=>r.signal===previous)?previous:window.first_signal;
  render();
}

function render(){
  const [window,scope]=active();
  const mode=by("mode").value;
  const row=scope.find(r=>r.signal===by("signal").value);
  const value=row[mode];
  const first=window[mode+"_first_ready"];
  show("start",first?"Первая достаточная дата "+pretty(first):"Первая достаточная дата UNKNOWN");
  show("ready",window[mode+"_ready"]+" / "+window.required);
  show("streak",window[mode+"_longest"]);
  show("years",window[mode+"_full_years"]);
  show("unknown",window[mode+"_unknown"]);
  show("selected","Сигнал "+pretty(row.signal));
  show("management","Месяц управления "+row.return_month);
  show("outcome",value===1?"Диагностический порог пройден":value===0?"Условие не прошло":"Достаточность UNKNOWN");
  const why=row[reasonField[mode]];
  show("reason",why?(labels[why]||why):"Проверка по готовым маскам");
  const snapshot=by("snapshot"), calendar=by("calendar");
  snapshot.replaceChildren();calendar.replaceChildren();
  line(snapshot,"Строки состава",num(row.rows));
  line(snapshot,"P из состава",num(row.p)+" / "+num(row.rows));
  line(snapshot,"H60 из состава",num(row.h60)+" / "+num(row.rows));
  line(snapshot,"Полная маска",row.full_mask===1?"Есть":row.full_mask===0?"Вне области":"UNKNOWN");
  line(calendar,"Первая сессия для входа",pretty(row.entry_date));
  line(calendar,"Следующее решение по оси",row.next_decision?pretty(row.next_decision):
    (row.next_closing===data.terminal.valuation_only?"Конец опыта":"UNKNOWN"));
  line(calendar,"Следующая дата с порогом",row["next_"+mode]?pretty(row["next_"+mode]):"До конца окна отсутствует");
  line(calendar,"Необходимое прошлое",row.required_history_first+" / "+row.required_history_last);
  if(row.first_missing_history_month) line(calendar,"Первый пробел состава или концов",row.first_missing_history_month);
  if(row.next_closing===data.terminal.valuation_only) line(calendar,"Контрольная оценка",pretty(data.terminal.valuation_only));
  bars(scope,row,mode);
}

for(const item of data.windows) by("window").add(new Option(item.years+" лет",String(item.years)));
by("window").value="50";
by("window").addEventListener("change",resetSignals);
by("mode").addEventListener("change",render);
by("signal").addEventListener("change",render);
resetSignals();
