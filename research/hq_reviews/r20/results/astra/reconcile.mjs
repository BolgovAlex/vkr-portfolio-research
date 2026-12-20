// Separate exact audit of the published CSV. The archived proofs are checked by
// review_kelly.mjs and review_m.cjs. This projection joins their two branches
// using the supplied evidence tables. No use of expected_targets to compute rows.
function reconcile(raw) {
  function assert(test, message) { if (!test) throw new Error(message); }
  function num(v) {
    const s = String(v);
    assert(/^-?\d+([.]\d+|\/[1-9]\d*)?$/.test(s),"invalid number "+s);
    if (s.includes("/")) return s.split("/").map(BigInt);
    return [BigInt(s.replace(".","")),10n**BigInt((s.split(".")[1]||"").length)];
  }
  function floor(w,n,p) {
    const [a,b]=num(w),[c,d]=num(n),[e,f]=num(p);
    assert(a>=0n && c>0n && e>0n,"negative or zero");
    return String((a*c*f)/(b*d*e));
  }
  function csv(name, keys) {
    const [fields,...rows]=raw[name].trim().split(/\r?\n/).map(x=>x.split(","));
    const map=new Map();
    for (const cells of rows) {
      assert(cells.length===fields.length,name+" shape");
      const r=Object.fromEntries(fields.map((f,i)=>[f,cells[i]]));
      const key=keys.map(f=>r[f]).join("/");
      assert(!map.has(key),"duplicate "+key);
      map.set(key,r);
    }
    return map;
  }
  const id=["model","signal","security_id"], states=csv("balances.csv",id.slice(0,2));
  const inst=csv("instruments.csv",id), k=csv("kelly_evidence.csv",id);
  const m=csv("markowitz_evidence.csv",["signal","security_id","interpolation","current_representation"]);
  assert(inst.size===106 && states.size===6 && k.size===70 && m.size===144,"incomplete support");
  const modes=["separate/exact","separate/binary64","once/exact","once/binary64"];
  const header="model,signal,security_id,rule_status,target_shares";
  const out=[header], diag=[header+",held,sep_exact,sep_binary,once_exact,once_binary,classification"];
  for (const day of ["2019-12-31","2020-01-31"]) for (const model of ["H","B","M"]) {
    const state=model+"/"+day, n=states.get(state).nav_usd;
    for (const key of [...inst.keys()].filter(x=>x.startsWith(state+"/")).sort()) {
      const row=inst.get(key), {security_id:sec,held_shares:held,mark_usd:p}=row;
      let lots, kind;
      if (model==="M") {
        const rows=modes.map(t=>m.get(day+"/"+sec+"/"+t));
        assert(rows.every(x=>x.status==="CERTIFIED" && x.classification===rows[0].classification),key);
        kind=rows[0].classification;
        if(kind==="hold_interior") assert(rows.every(x=>num(x.hold_slack)[0]>0n),key);
        lots=rows.map(x=>floor(x.exact_target_fraction,n,p));
      } else {
        const x=k.get(key);
        kind=x.classification;
        lots=[x.sep_exact_lots,x.sep_binary_lots,x.once_exact_lots,x.once_binary_lots];
        if(kind==="HOLD") assert(num(x.margin_min)[0]>0n,key);
        else assert(floor(x.shares_lower,1,1)===lots[0] && floor(x.shares_upper,1,1)===lots[0],key);
      }
      const hold=kind==="HOLD"||kind==="hold_interior";
      assert(hold ? (BigInt(held)>0n && lots[0]===held && lots[2]===held) : new Set(lots).size===1,key);
      const result=[model,day,sec,hold?"HOLD":"CELL",hold?held:lots[0]];
      out.push(result.join(","));
      diag.push([...result,held,...lots,kind].join(","));
    }
  }
  assert(out.length===107,"not 106 results");
  return {targets:out.join("\n")+"\n", diagnostic:diag.join("\n")+"\n"};
}

import {readFileSync} from "node:fs";
import {createHash} from "node:crypto";
import {basename} from "node:path";
const read=name=>readFileSync(new URL(name,import.meta.url),"utf8");
const manifest=JSON.parse(read("inputs.json"));
const raw={};
function verified(name) {
  const b=readFileSync(name);
  if(createHash("sha256").update(b).digest("hex")!==manifest.sha256[name]) throw Error(name);
  return b.toString("utf8");
}
for (const name of manifest.input_files) raw[basename(name)]=verified(name);
const {targets,diagnostic}=reconcile(raw);
const sorted=s=>s.trim().split(/\r?\n/).sort().join("\n");
if (targets!==read("expected_targets.csv") || diagnostic!==read("audit.csv") ||
    sorted(targets)!==sorted(verified(manifest.check_only))) throw Error("CSV mismatch");
console.log("PASS independent projection 106");
