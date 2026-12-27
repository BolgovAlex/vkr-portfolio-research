"""Значения ошибок на одном составе выпусков и дат"""
from decimal import Decimal
from fractions import Fraction


def figure(folder, monthly):
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1180" height="728" viewBox="0 0 1180 728" role="img" aria-labelledby="t d">',
             '<title id="t">Разность ошибок прогнозов по девяти полным интервалам</title>',
             '<desc id="d">Во всех трех сравнениях средняя разность отрицательна, а без сигнала 31 марта становится положительной</desc>',
             '<rect width="1180" height="728" fill="#ffffff"/>',
             '<g font-family="Arial, Helvetica, sans-serif" fill="#122d42">']
    def label(x,y,msg,size=20,color="#122d42",bold=False,anchor="start"):
        weight = 700 if bold else 400
        parts.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{color}" font-weight="{weight}">{msg}</text>')
    def line(y):
        parts.append(f'<path d="M32 {y}H1148" stroke="#b8cad5" fill="none"/>')
    def number(x):
        return format(Decimal(x.numerator)/Decimal(x.denominator), "+.2f").replace(".",",").replace("-","−")
    label(32,43,"Как один месяц влияет на оценку прогноза",32,bold=True)
    label(32,79,"Ошибка бустинга минус ошибка исторического прогноза, в базисных пунктах доходности",22)
    label(32,118,"−  Меньше ошибка бустинга",20,"#006952",True)
    label(401,118,"+  Меньше ошибка исторического прогноза",20,"#9f430b",True)
    line(140)
    label(40,173,"Сигнал",20,bold=True)
    dates = sorted(set(r["signal"] for r in monthly))
    selected = "2020-03-31"
    j = dates.index(selected)
    parts.append(f'<rect x="32" y="{187+39*j}" width="1116" height="39" fill="#e1eff6"/>')
    for i,date in enumerate(dates):
        label(40,214+i*39,".".join(reversed(date.split("-"))),21,bold=date==selected)
    line(544)
    label(40,579,"Среднее",21,bold=True)
    label(40,620,"Без 31 марта",21,bold=True)
    line(641)
    groups = (("three_quantiles","Три квантиля"),("marginal_crps","CRPS выпуска"),("basket_crps","CRPS корзины"))
    for j,(measure,title) in enumerate(groups):
        x = 183+323*j
        label(x+157,173,title,20,bold=True,anchor="middle")
        data = {r["signal"]:r["delta_bp"] for r in monthly if r["measure"] == measure}
        values = [data[k] for k in dates]
        avg = sum(values)/len(values)
        omit = (sum(values)-data[selected])/(len(values)-1)
        if not (avg < 0 < omit):
            raise ValueError(measure)
        scale = max(map(abs, values))
        for i,v in enumerate(values+[avg,omit]):
            y = 206+39*i if i < 9 else 571+41*(i-9)
            color = "#006952" if v < 0 else "#9f430b"
            length = round(Fraction(97)*v/scale, 2)
            center = x+118
            parts.append(f'<path d="M{center} {y-14}v28" stroke="#82929e"/>')
            if v:
                parts.append(f'<rect x="{float(center+min(0,length)):.2f}" y="{y-7}" width="{float(abs(length)):.2f}" height="14" fill="{color}"/>')
            label(x+310,y+8,number(v),21,color,i>=9 or i==dates.index(selected),"end")
    label(32,675,"У каждой колонки своя шкала. Сравнивать длины полос можно только внутри одной колонки",19)
    label(32,706,"В каждом интервале 16 выпусков. У корзины по 5% на выпуск, еще 20% в деньгах",19)
    parts.append("</g></svg>")
    (folder/"comparison.svg").write_text("\n".join(parts)+"\n", encoding="utf-8")
