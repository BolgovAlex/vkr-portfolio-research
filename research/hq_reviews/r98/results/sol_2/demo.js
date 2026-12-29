"use strict";

const data = JSON.parse(document.getElementById("r98-data").textContent);
const models = data.models;
const palettes = { H: "#2157a6", B: "#08775f", M: "#9e4b14" };
const elements = Object.fromEntries(
  ["year", "rate", "length", "period", "progress", "stop", "reasons", "capital", "domain",
    "range-note", "coverage", "leader", "books", "nav", "drawdown"].map(id => [id, document.getElementById(id)])
);
const decimal = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 3 });
const cents = new Intl.NumberFormat("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const month = new Intl.DateTimeFormat("ru-RU", { month: "short", timeZone: "UTC" });
const ns = "http://www.w3.org/2000/svg";
const absent = "н/д";

function usd(micro) {
  return micro == null ? absent : cents.format(micro / 1e6) + " USD";
}

function asFraction(value) {
  const [numerator, denominator = "1"] = value.split("/");
  return Number(numerator) / Number(denominator);
}

function showDate(value) {
  return value == null ? absent : value.split("-").reverse().join(".");
}

function issueText(reason) {
  const { model, check, status } = reason;
  if (check === "CASH" && status === "FAIL") {
    return model + " - не хватает " + usd(-reason.slack_micro) + " на сигнале";
  }
  if (check === "CASH" && reason.prior_status === "UNKNOWN") {
    return model + " - доступность выручки прежних пакетов на сигнале UNKNOWN";
  }
  if (check === "LIMIT" && status === "FAIL") {
    return model + " - число конфликтов цены с лимитом при исполнении " + reason.limit_conflicts;
  }
  if (check === "NAV") {
    return model + " - неположительная стоимость (" + status + ")";
  }
  return model + " - " + (check === "CASH" ? "касса на сигнале" : "лимит исполнения") + " (" + status + ")";
}

function item(list, label, value, strong = false) {
  const row = document.createElement("div");
  row.className = strong ? "strong" : "";
  const term = document.createElement("dt");
  term.textContent = label;
  const detail = document.createElement("dd");
  detail.textContent = value;
  row.append(term, detail);
  list.append(row);
}

function fillBooks(scenario) {
  const books = [];
  for (const model of models) {
    const { full_base: full, base, adjusted, buy_extra_micro: buy, sell_extra_micro: sell } = scenario.books[model];
    const card = document.createElement("article");
    card.className = "book";
    card.style.setProperty("--c", palettes[model]);
    const heading = document.createElement("div");
    heading.className = "book-title";
    const title = document.createElement("h3");
    title.textContent = model;
    heading.append(title);
    if (scenario.leaders.adjusted?.includes(model)) {
      const first = document.createElement("span");
      first.className = "lead";
      first.textContent = scenario.leaders.adjusted.length === 1 ? "Первое место" : "Первое место вничью";
      heading.append(first);
    }
    const fields = document.createElement("dl");
    item(fields, "NAV с поправкой", usd(adjusted?.nav_micro), true);
    item(fields, "Изменение от старта", usd(adjusted?.delta_nav_micro));
    item(fields, "Исходный NAV на отрезке", usd(base?.nav_micro));
    item(fields, "Исходный NAV за год", usd(full.nav_micro));
    item(fields, "Дополнительный расход", base ? usd(buy + sell) : absent);
    item(fields, "Логарифмический рост", adjusted ? decimal.format(Number(adjusted.log_bp)) + " б.п." : absent);
    item(fields, "Просадка до и после поправки",
      base ? [base, adjusted].map(row => decimal.format(100 * asFraction(row.drawdown)) + "%").join(" / ") : absent);
    item(fields, "Пик и дно с поправкой", adjusted ? showDate(adjusted.peak) + " / " + showDate(adjusted.trough) : absent);
    card.append(heading, fields);
    books.push(card);
  }
  elements.books.replaceChildren(...books);
}

function svg(tag, attributes = {}, text = null) {
  const node = document.createElementNS(ns, tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  if (text != null) node.textContent = text;
  return node;
}

function declines(values) {
  let peak = values[0];
  return values.map(value => {
    peak = Math.max(peak, value);
    return 100 * (value - peak) / peak;
  });
}

function axis(low, high) {
  const span = (high - low) / 4;
  const unit = 10 ** Math.floor(Math.log10(span));
  const step = unit * ([1, 2, 2.5, 5, 10].find(lead => lead * unit >= span) || 10);
  return { low: Math.floor(low / step) * step, high: Math.ceil(high / step) * step, step };
}

function linesFor(year, scenario, isDrawdown) {
  const values = [];
  for (const model of models) {
    const adjusted = scenario.books[model].path_nav;
    const base = year.nav[model].slice(0, adjusted.length);
    for (const [type, source] of [["base", base], ["solid", adjusted]]) {
      const amounts = isDrawdown ? declines(source) : source.map(value => value / 1e6);
      values.push({ model, type, amounts });
    }
  }
  return values;
}

function plot(element, year, scenario, isDrawdown) {
  const width = Math.max(240, element.clientWidth);
  const height = 226;
  const margin = { left: isDrawdown ? 45 : 64, right: 12, top: 10, bottom: 31 };
  const maxY = height - margin.bottom;
  const maxX = width - margin.right;
  const fullDates = year.dates.map(day => Date.parse(day));
  const x = t => margin.left + (t - fullDates[0]) * (maxX - margin.left) / (fullDates.at(-1) - fullDates[0]);
  const numberOfDates = scenario.transitions + 1;
  const lines = linesFor(year, scenario, isDrawdown);
  const values = lines.flatMap(line => line.amounts);
  const start = isDrawdown ? 0 : data.start_nav / 1e6;
  values.push(start);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const scale = axis(min === max ? min - (isDrawdown ? 1 : 1000) : min, max);
  const y = value => margin.top + (scale.high - value) * (maxY - margin.top) / (scale.high - scale.low);

  element.setAttribute("viewBox", [0, 0, width, height].join(" "));
  const metric = isDrawdown ? "Просадка от пика" : "Стоимость счета в долларах США";
  element.setAttribute("aria-label", metric + ". " + (scenario.status === "OK" ?
    "Общий отрезок по " + showDate(scenario.through) : "Нет подтвержденного перехода"));
  const nodes = [];
  if (scenario.transitions < scenario.total_transitions) {
    const end = scenario.through ? x(Date.parse(scenario.through)) : margin.left;
    nodes.push(svg("rect", { x: end, y: margin.top, width: maxX - end, height: maxY - margin.top, class: "shade" }));
    if (scenario.first_block_date) {
      const stopX = x(Date.parse(scenario.first_block_date));
      nodes.push(svg("line", { x1: stopX, y1: margin.top, x2: stopX, y2: maxY, class: "cut" }));
    }
  }
  const ticks = Math.round((scale.high - scale.low) / scale.step);
  for (let i = 0; i <= ticks; i += 1) {
    const val = scale.low + i * scale.step;
    const text = decimal.format(Math.abs(val) < 1e-10 ? 0 : val);
    nodes.push(svg("line", { x1: margin.left, y1: y(val), x2: maxX, y2: y(val), class: "axis" }));
    nodes.push(svg("text", { x: margin.left - 7, y: y(val) + 4, "text-anchor": "end" },
      text + (isDrawdown ? "%" : "")));
  }
  const firstYear = Number(scenario.year);
  const every = width < 360 ? 4 : width < 610 ? 3 : 2;
  for (let m = 0; m < 12; m += every) {
    const tick = Date.UTC(firstYear, m, 1);
    nodes.push(svg("text", { x: x(tick), y: maxY + 19, "text-anchor": m === 0 ? "start" : "middle" },
      month.format(tick).replace(".", "")));
  }
  nodes.push(svg("text", { x: maxX, y: maxY + 19, "text-anchor": "end" }, "31.12"));
  if (scenario.status === "OK") {
    for (const { model, type, amounts } of lines) {
      const coords = amounts.slice(0, numberOfDates).map((value, i) =>
        (i === 0 ? "M " : "L ") + x(fullDates[i]).toFixed(2) + " " + y(value).toFixed(2)
      );
      nodes.push(svg("path", { d: coords.join(" "), class: type, stroke: palettes[model], "data-model": model }));
    }
  } else {
    nodes.push(svg("text", { x: (margin.left + maxX) / 2, y: (margin.top + maxY) / 2,
      "text-anchor": "middle" }, "Нет подтвержденного перехода"));
  }
  element.replaceChildren(...nodes);
}

function selected() {
  const year = elements.year.value;
  return { archive: data.archive[year], scenario: data.cases[year][elements.rate.value] };
}

function renderPlots() {
  const { archive, scenario } = selected();
  plot(elements.nav, archive, scenario, false);
  plot(elements.drawdown, archive, scenario, true);
}

function render() {
  const { archive, scenario } = selected();
  elements.length.textContent = scenario.transitions + " / " + scenario.total_transitions + " переходов";
  elements.period.textContent = scenario.through ? showDate(scenario.start) + " - " + showDate(scenario.through) : "Нет общего закрытия";
  elements.progress.max = scenario.total_transitions;
  elements.progress.value = scenario.transitions;
  elements.stop.textContent = scenario.first_block_date ? showDate(scenario.first_block_date) : "До конца года";
  elements.reasons.textContent = scenario.reasons.length ? scenario.reasons.map(issueText).join(" / ") :
    "В двух проверках не встретилось препятствий";
  elements.capital.textContent = usd(data.start_nav);
  const domain = archive.domain;
  const boundary = scenario.reasons.some(reason => reason.status === "UNKNOWN") ? "Область штаба до " : "Весь год до ";
  elements.domain.textContent = domain.last_bp ?
    boundary + decimal.format(asFraction(domain.last_bp)) + " б.п." : "Область " + domain.status;
  elements["range-note"].textContent = scenario.status === "UNKNOWN" ?
    "UNKNOWN - сравнение недоступно" : "По " + showDate(scenario.through) + " включительно";
  const record = scenario.record_coverage;
  elements.coverage.textContent = record.first_missing_date ?
    "Подач без собственного наблюдения исполнения за год " + record.missing_submissions +
    (record.through ? ". При требовании полноты общий отрезок доступен до " + showDate(record.through) + " включительно" :
      ". Подтвержденный отрезок UNKNOWN") :
    "Все подачи этого года имеют собственные записи исполнения";
  const leaders = scenario.leaders;
  elements.leader.textContent = leaders.base ?
    "Первое место - " + leaders.full_base.join(", ") + " за год / " + leaders.base.join(", ") +
    " на исходном отрезке / " + leaders.adjusted.join(", ") + " с поправкой" :
    "UNKNOWN - есть стартовая оценка, итог сравнения не определен";
  fillBooks(scenario);
  renderPlots();
}

for (const year of data.years) elements.year.add(new Option(year, year));
for (const rate of data.rates) elements.rate.add(new Option(rate + " б.п. (" + cents.format(rate / 100) + "%)", rate));
elements.year.value = "2020";
elements.rate.value = "10";
elements.year.addEventListener("change", render);
elements.rate.addEventListener("change", render);
const charts = document.querySelector(".charts");
new ResizeObserver(renderPlots).observe(charts);
render();
