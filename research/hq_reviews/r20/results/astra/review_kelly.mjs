// R20, independent H/B audit. No optimizer, no imports from the author.
// Input: raw certificate strings (state files keyed by basename), instruments and balances.
const req = (ok,msg) => { if (!ok) throw Error(msg); };
function frac(a) {
  const s = String(a);
  req(/^-?\d+([.]\d+|\/[1-9]\d*)?$/.test(s), "bad rational:"+s);
  if (s.includes("/")) return s.split("/").map(BigInt);
  const pos=s.indexOf(".");
  return [BigInt(s.replace(".","")),pos<0?1n:10n**BigInt(s.length-1-pos)];
}
const mul=([a,b],[c,d])=>[a*c,b*d], div=([a,b],[c,d])=>[a*d,b*c];
const plus=([a,b],[c,d])=>[a*d+b*c,b*d], sub=([a,b],[c,d])=>[a*d-b*c,b*d];
const cmp=([a,b],[c,d])=>a*d<b*c?-1:a*d>b*c?1:0;
const eq=(a,b)=>cmp(a,b)===0, abs=([a,b])=>[a<0n?-a:a,b];
const min=(a,b)=>cmp(a,b)<0?a:b, max=(a,b)=>cmp(a,b)>0?a:b;
const zero=frac("0"), floor=([a,b])=>{req(a>=0n&&b>0n,"negative or undefined");return String(a/b)};
const inside=(v,[l,h])=>cmp(l,v)<=0&&cmp(v,h)<=0;
function binary([n,d]) {
  // Nonnegative normal inputs or zero. Scale to a 53-bit binary significand.
  if (!n) return zero;
  let m=1n;
  while (m*n<(1n<<52n)*d) m*=2n;
  let q=(m*n)/d, r=(m*n)%d;
  if (2n*r>d||(2n*r===d&&q%2n)) ++q;
  return [q,m];
}
function csv(text,n) {
  const rows=new Map();
  for(const s of text.trim().split(/\r?\n/).slice(1)) {
    const parts=s.split(","), key=parts.splice(0,n).join("/");
    req(!rows.has(key),"duplicate "+key);
    rows.set(key,parts);
  }
  return rows;
}
const names=["separate/exact","separate/binary64","once/exact","once/binary64"];
function resolve(raw) {
  const bal=csv(raw["balances.csv"],2), inst=csv(raw["instruments.csv"],3);
  const rows=new Map();
  for(const day of ["2019-12-31","2020-01-31"]) for (const book of ["H","B"]) {
    const id=book+"/"+day;
    const {state:s,cases}=JSON.parse(raw[book+"_"+day+".json"]);
    const nav=frac(s.nav_usd), ids=[...s.ids,...s.outside];
    req(s.day===day&&s.model===book&&s.ids.length===16&&new Set(ids).size===ids.length&&
        Object.keys(s.positions).length===ids.length,"universe "+id);
    req(eq(nav,frac(bal.get(id)[0]))&&eq(frac(s.available_usd),frac(bal.get(id)[1])),"cash "+id);
    const casesByName=new Map(cases.map(c=>[c.rounding+"/"+c.current,c]));
    req(cases.length===4&&names.every(k=>casesByName.has(k)),"modes "+id);
    for(const c of cases) {
      req(c.status==="PASS"&&c.day===day&&c.model===book&&c.ids.join()==s.ids.join()&&
          c.current_weights.length===ids.length,"case "+id);
      req(c.active_total&&cmp(frac(c.lambda_bounds[0]),zero)>0&&
          inside(frac(c.lambda), c.lambda_bounds.map(frac))&&cmp(frac(c.h_bounds[0]),zero)>0,
          "multiplier "+id);
      if(c.dependent_total) req(inside(frac(c.lambda),c.dual_window.map(frac))&&
          c.face.filter(f=>f.startsWith("upper")).length===8,"dual "+id);
    }
    for (const [j,key] of ids.entries()) {
      const rowKey=id+"/"+key, p=s.positions[key], [held,mark]=inst.get(rowKey);
      req(String(p.held)===held&&Number.isSafeInteger(p.held)&&p.held>=0&&eq(frac(p.price),frac(mark)),
          "position "+rowKey);
      const step=div(frac(mark),nav), exact=mul(step,frac(held));
      const floors=[], lows=[], highs=[], margins=[], faces=[];
      for (const name of names) {
        const c=casesByName.get(name), current=frac(c.current_weights[j]);
        req(eq(current,c.current==="exact"?exact:binary(exact)),"current "+rowKey);
        const face=j>=16?"exit":c.face[j];
        faces.push(face);
        let [l,h]=j>=16?[zero,zero]:c.x_bounds[j].map(frac);
        req(cmp(l,h)<=0&&cmp(l,zero)>=0,"bounds "+rowKey);
        if (j>=16) req(p.held>0,"exit "+rowKey);
        else {
          const [b0,b1]=c.beta_bounds[j].map(frac);
          req(inside(frac(c.beta[j]),[b0,b1])&&
              (face.startsWith("upper")?cmp(b0,zero)>0:eq(b0,zero)&&eq(b1,zero)),
              "beta "+rowKey);
          if(face==="hold"){
            const [g0,g1]=c.gradient_bounds[j].map(frac),[a0,a1]=c.lambda_bounds.map(frac);
            const [w0,w1]=c.h_bounds.map(frac);
            const dist=max(abs(sub(g0,a1)),abs(sub(g1,a0)));
            const mu=frac(c.margin[key]);
            req(p.held>0&&inside(current,[l,h])&&cmp(h,div(frac(c.after_fee[0]),frac(10)))<0&&
                cmp(w0,dist)>0&&cmp(mu,zero)>0&&cmp(mu,w1)<=0,"kink "+rowKey);
            margins.push(mu);
            l=h=current;
          }else if(face==="zero") req(eq(h,zero)&&cmp(frac(c.zero_slack[key]),zero)>0,"zero "+rowKey);
          else req(face.endsWith("buy")?cmp(l,current)>0:face.endsWith("sell")&&cmp(h,current)<0,
                   "side "+rowKey);
        }
        const low=div(l,step), high=div(h,step);
        req(floor(low)===floor(high),"boundary "+rowKey);
        lows.push(low); highs.push(high); floors.push(floor(low));
      }
      req(new Set(faces).size===1,"face disagreement "+rowKey);
      const hold=margins.length===4;
      req(hold||new Set(floors).size===1,"cell disagreement "+rowKey);
      const face=faces[0], kind=face==="zero"&&p.held?"LIQUIDATE":face.split("_").pop().toUpperCase();
      rows.set(rowKey,{rule:hold?"HOLD":"CELL",quantity:hold?held:floors[0],symbol:s.tickers[j]||key,
                       face,kind,floors,held,lo:lows.reduce(min),hi:highs.reduce(max),
                       margin:hold?margins.reduce(min):null});
    }
  }
  req(rows.size===70&&[...inst.keys()].filter(k=>/^[HB]\//.test(k)).length===70,"coverage");
  return rows;
}
function evidence(rows,text) {
  const items=csv(text,3);
  req(items.size===rows.size,"evidence size");
  for (const [key,x] of rows) {
    const [kind,face,margin,low,high,...floors]=items.get(key);
    req(x.kind===kind&&x.face===face&&(x.margin?eq(frac(margin),x.margin):margin==="")&&
        eq(x.lo,frac(low))&&eq(x.hi,frac(high))&&floors.join()===x.floors.join(),"evidence "+key);
  }
}

function compare(rows,expected) {
  const dst=csv(expected,3);
  const counts={}, selected=[];
  req([...dst.keys()].filter(k=>/^[HB]\//.test(k)).length===70,"output coverage");
  for (const [k,v] of rows){
    const [status,q]=dst.get(k);
    req(v.rule===status&&v.quantity===q,"target "+k);
    const group=k.slice(0,12);
    counts[group]??={};
    counts[group][v.kind]=(counts[group][v.kind]||0)+1;
    if(v.rule==="HOLD"||["PEP","FE","RSG","VZ"].includes(v.symbol))
      selected.push([k,v.symbol,v.held,v.rule,q,...v.floors]);
  }
  return {matched:rows.size,counts,selected};
}
function negative(raw) {
  const file="H_2020-01-31.json", refused={};
  function challenge(name,change){
    const d=JSON.parse(raw[file]);
    change(d);
    try {const test=resolve({...raw,[file]:JSON.stringify(d)});evidence(test,raw["kelly_evidence.csv"]);}
    catch(e){refused[name]=String(e.message);return;}
    throw Error("failed to reject "+name);
  }
  challenge("missing mode",d=>d.cases.pop());
  challenge("repeated mode",d=>d.cases[2]=d.cases[1]);
  challenge("negative lambda",d=>d.cases[0].lambda="-1");
  challenge("negative beta",d=>d.cases[2].beta[5]="-1");
  challenge("zero slack",d=>d.cases[3].margin["CUSIP.713448108"]="0");
  challenge("wrong current",d=>d.cases[1].current_weights[9]="1/100");
  challenge("wrong exit",d=>d.cases[2].current_weights.pop());
  challenge("holding changed",d=>++d.state.positions["CUSIP.713448108"].held);
  challenge("zero inflated",d=>d.cases[0].x_bounds[0][1]="1/100000000");
  challenge("straddling cell",d=>d.cases[1].x_bounds[3][1]="1/10");
  challenge("foreign book",d=>d.cases[0].model="B");
  challenge("wrong signal",d=>d.state.day="2019-12-31");
  req(floor(frac("20999999999999999999/1000000000000000000"))==="20"&&
      floor(frac(21))==="21"&&floor(frac("21.000000000000000001"))==="21"&&
      floor(frac(22))==="22","half-open cell");
  return refused;
}

import {readFileSync} from "node:fs";
import {createHash} from "node:crypto";
import {basename} from "node:path";
const manifest=JSON.parse(readFileSync(new URL("./inputs.json",import.meta.url),"utf8"));
function readPinned(path){
  const bytes=readFileSync(path);
  req(createHash("sha256").update(bytes).digest("hex")===manifest.sha256[path],"SHA-256 "+path);
  return bytes.toString("utf8");
}
const allowed=manifest.input_files.filter(x=>x.startsWith("S09_M4/certificates/")||
  ["instruments.csv","balances.csv","kelly_evidence.csv"].includes(basename(x)));
req(allowed.length===7,"seven H/B sources");
const raw=Object.fromEntries(allowed.map(k=>[basename(k),readPinned(k)]));
const rows=resolve(raw);
evidence(rows,raw["kelly_evidence.csv"]);
const reference=compare(rows,readPinned(manifest.check_only));
if (process.argv[2]) compare(rows,readFileSync(process.argv[2],"utf8"));
console.log(JSON.stringify({...reference,rejected:negative(raw)},null,2));
