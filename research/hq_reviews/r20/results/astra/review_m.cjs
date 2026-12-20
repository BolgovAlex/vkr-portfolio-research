// R20. Independent verifier for M. Node.js, no packages.
// Usage: node review_m.cjs INPUT_DIR OUTPUT_DIR
"use strict"
function reviewM(read) {
  const ok = (v, label) => { if (!v) throw Error(label) }
  const gcd = (a,b) => {while (b) [a,b] = [b,a%b]; return a < 0n ? -a : a}
  const lcm = (a,b) => a/gcd(a,b)*b
  function Q(v) {
    if (Array.isArray(v)) return v
    const s = String(v)
    ok(/^-?\d+([/.]\d+)?$/.test(s), "number")
    if (s.includes(".")) return [BigInt(s.replace(".","")),10n**BigInt(s.split(".")[1].length)]
    const [a,b=1n] = s.split("/").map(BigInt)
    ok(b > 0n, "denominator")
    return [a,b]
  }
  function op(a,b,k) {
    const [x,y]=Q(a), [z,t]=Q(b)
    const n=k==="*"?x*z:k==="/"?x*t:x*t+(k==="+"?1n:-1n)*y*z
    const d=k==="/"?y*z:y*t
    ok(d>0n,"denominator")
    const g=gcd(n,d)
    return [n/g,d/g]
  }
  const add=(a,b)=>op(a,b,"+"), sub=(a,b)=>op(a,b,"-"), mul=(a,b)=>op(a,b,"*"), div=(a,b)=>op(a,b,"/")
  const cmp=(a,b)=>sub(a,b)[0], eq=(a,b)=>cmp(a,b)===0n, positive=x=>cmp(x,0)>0n
  const abs=x=>cmp(x,0)<0n?sub(0,x):Q(x)
  const sum=arr=>arr.reduce(add,0)
  const floor=v=>{const [n,d]=Q(v);ok(n>=0n,"negative shares");return String(n/d)}
  function binary(q) {
    // Exact round-to-nearest-even of nonnegative normal inputs in the archive.
    const [a,b]=Q(q)
    ok(a>=0n && a<=b,"current domain")
    if(!a) return [0n,1n]
    let unit=1n
    while(a*unit < b) unit*=2n
    unit <<= 52n
    let n=a*unit/b, residue=2n*(a*unit%b)
    if(residue>b || (residue===b && n%2n)) n++
    return [n,unit]
  }
  function dyadic(x) {
    const buf=new DataView(new ArrayBuffer(8))
    buf.setFloat64(0,x)
    const v=buf.getBigUint64(0), e=Number((v>>52n)&2047n)
    if(!x) return [0n,1n]
    ok(e>0 && e<=1075,"matrix entry")
    return [((1n<<52n)|(v&((1n<<52n)-1n)))*(v>>63n?-1n:1n),1n<<BigInt(1075-e)]
  }
  function matrix(data,ids,case_,key) {
    // Compute returns and gradients with one integer scale. C has divisor 60.
    ok(data.length===60 && data.every(row=>row.length===16),key+" dimensions")
    const v=data.map(row=>row.map(dyadic))
    const D=v.flat().reduce((d,entry)=>lcm(d,entry[1]),1n)
    const r=v.map(row=>row.map(([n,d])=>n*(D/d)))
    const w=ids.map(id=>Q(case_.positions[id].weight))
    const W=w.reduce((d,entry)=>lcm(d,entry[1]),1n)
    const a=w.map(([n,d])=>n*(W/d))
    const y=r.map(row=>row.reduce((total,t,j)=>total+t*a[j],0n))
    const sy=y.reduce((a,b)=>a+b,0n)
    const min=y.reduce((a,b)=>a<b?a:b)
    ok(eq(add(case_.capital,[min,W*D]), case_.gross_min) && positive(case_.gross_min),key+" gross")
    ids.forEach((id,j)=>{
      const num=r.reduce((v,row,s)=>v+row[j]*(60n*D*W-3n*(60n*y[s]-sy)),0n)
      ok(eq([num,3600n*D*D*W],case_.positions[id].gradient),key+" "+id+" gradient")
    })
    // Leading minors of the centered Gram. Verify the smallest LDL pivot as well.
    const col=ids.map((_,j)=>r.reduce((n,row)=>n+row[j],0n))
    const g=ids.map((_,i)=>ids.map((_,j)=>60n*r.reduce((n,row)=>n+row[i]*row[j],0n)-col[i]*col[j]))
    let previous=1n, minimum=null
    for(let i=0;i<16;++i) {
      const pivot=g[i][i]
      ok(pivot>0n,key+" determinant")
      const ratio=[pivot,previous*3600n*D*D]
      if(minimum===null || cmp(ratio,minimum)<0n) minimum=ratio
      for(let j=i+1;j<16;++j) for(let k=i+1;k<16;++k)
        g[j][k]=(pivot*g[j][k]-g[j][i]*g[i][k])/previous
      previous=pivot
    }
    ok(case_.positive_covariance_pivots===16 && eq(minimum,case_.minimum_covariance_pivot),key+" covariance")
  }
  function table(raw) {
    const [header,...body]=raw.trim().split(/\r?\n/).map(x=>x.split(","))
    ok(new Set(header).size===header.length,"duplicate header")
    return body.map(row=>{
      ok(header.length===row.length,"missing value")
      return Object.fromEntries(header.map((k,i)=>[k,row[i]]))
    })
  }
  const map=(rows,key)=>{const m=new Map(rows.map(x=>[key(x),x]));ok(m.size===rows.length,"duplicate");return m}
  const instruments=table(read("instruments.csv"))
  const balances=map(table(read("balances.csv")).filter(x=>x.model==="M"),x=>x.signal)
  const keys=(entries)=>Object.keys(entries).sort().join(",")
  const dates=["2019-12-31","2020-01-31"]
  const modes=["separate/exact","separate/binary64","once/exact","once/binary64"]
  function derive(cert,ev) {
    const refs=map(ev,r=>[r.signal,r.security_id,r.interpolation,r.current_representation].join(","))
    ok(refs.size===144 && balances.size===2 && keys(cert)===dates.join(","),"coverage")
    const results=[]
    for(const day of dates) {
      const m=cert[day], h=JSON.parse(read("H_"+day+".json"))
      const ids=h.state.ids, nav=balances.get(day).nav_usd
      const rows=name=>map(instruments.filter(r=>r.model===name && r.signal===day),r=>r.security_id)
      const held=rows("M"), history=rows("H")
      const names=[...held.keys()].sort()
      const cells=Object.fromEntries(names.map(id=>[id,[]]))
      ok(positive(nav) && eq(m.nav,nav) && eq(m.cash,balances.get(day).settled_usd),day+" NAV")
      ok(h.state.model==="H" && h.state.day===day && ids.length===16 &&
         keys(m.fixed_archive_face)===[...ids].sort().join(",") && !keys(m.face_conflicts),day+" universe")
      ok(keys(m.combinations)===[...modes].sort().join(","),day+" modes")
      const marked=names.map(id=>{
        const z=held.get(id)
        ok(/^\d+$/.test(z.held_shares) && positive(z.mark_usd) && eq(history.get(id).mark_usd,z.mark_usd),day+" "+id+" prices")
        return mul(z.held_shares,z.mark_usd)
      })
      ok(eq(sum(marked),m.marked_equity) && eq(sum([m.cash,m.marked_equity,m.unsettled,m.receivables]),nav),day+" money")
      for(const mode of modes) {
        const [interp,repr]=mode.split("/")
        const c=m.combinations[mode], k=day+" "+mode
        ok(c.status==="CERTIFIED" && c.errors.length===0 && keys(c.positions)===names.join(","),k+" certificate")
        const A=c.capital, hwidth=c.half_width, lambda=c.risk_multiplier
        ok(positive(lambda) && positive(hwidth) && positive(A) && eq(c.total_slack,0),k+" capital")
        let exit=0, turn=0, total=0, beta=0
        for(let j=0;j<names.length;j++) {
          const id=names[j], v=c.positions[id], x=v.weight, row=held.get(id), tag=k+" "+id
          const key=[day,id,interp,repr].join(",")
          const e=refs.get(key), curr=div(marked[j],nav), base=repr==="exact"?curr:binary(curr)
          ok(e && e.status==="CERTIFIED" && e.classification===v.classification && e.face_label===v.face_label &&
             eq(v.current,base) && eq(e.exact_target_fraction,x),tag+" evidence")
          ok(cmp(x,0)>=0n,tag+" nonnegative")
          const face=ids.includes(id)?m.fixed_archive_face[id]:"fixed_zero_outside_universe"
          ok(face===v.face_label,tag+" face")
          const locked=face==="hold"
          const quantity=floor(div(mul(nav,x),row.mark_usd))
          cells[id].push([locked,quantity])
          total=add(total,x);turn=add(turn,abs(sub(x,base)))
          if(!locked)ok(!e.hold_slack && v.hold_slack==null,tag+" false hold")
          if(!ids.includes(id)){
            ok(v.classification==="exit" && positive(base) && eq(x,0) && eq(v.exit_turnover,base),tag+" exit")
            exit=add(exit,base);continue
          }
          const b=v.name_multiplier, residual=sub(sub(v.gradient,lambda),b), gap=sub(div(A,10),x)
          ok(eq(gap,v.upper_slack) && cmp(gap,0)>=0n && cmp(b,0)>=0n && eq(mul(gap,b),0) &&
             eq(residual,v.residual),tag+" KKT")
          beta=add(beta,b)
          const lower=v.lower_multiplier===null?0:v.lower_multiplier
          ok(cmp(lower,0)>=0n && eq(mul(x,lower),0) && eq(add(residual,lower),mul(hwidth,v.subgradient)),tag+" stationarity")
          if(locked) {
            ok(v.classification==="hold_interior" && positive(base) && eq(x,base) && positive(gap) &&
               eq(v.hold_slack_left,add(hwidth,residual)) && eq(v.hold_slack_right,sub(hwidth,residual)) &&
               eq(v.hold_slack,sub(hwidth,abs(residual))) && positive(v.hold_slack) && eq(e.hold_slack,v.hold_slack),tag+" strict hold")
          } else if(face==="zero") {
            ok(v.classification==="zero" && eq(x,0) && eq(v.subgradient,positive(base)?-1:1) && positive(lower),tag+" zero")
          } else {
            ok(["buy","top_buy"].includes(face) && v.classification==="buy" && cmp(x,base)>0n &&
               eq(v.subgradient,1) && (face==="top_buy"?positive(b):positive(gap)),tag+" buy")
          }
        }
        ok(eq(mul("3/10000",sum([1,mul("4/5",lambda),div(beta,10)])),hwidth),k+" half width")
        ok(eq(exit,c.exit_turnover) && eq(turn,c.turnover) && eq(A,sub(1,mul(turn,"3/10000"))) && eq(total,mul(A,"4/5")),k+" budgets")
        matrix(h.matrices[interp],ids,c,k)
      }
      for(const id of names) {
        const v=cells[id], heldQty=held.get(id).held_shares
        ok(v.length===4 && v.every(([hold])=>hold===v[0][0]),id+" hold consistency")
        const counts=v.map(c=>c[1]), strict=v[0][0]
        ok(strict?(counts[0]===heldQty && counts[2]===heldQty):new Set(counts).size===1,id+" floors")
        results.push({model:"M",signal:day,security_id:id,rule_status:strict?"HOLD":"CELL",
                      target_shares:strict?heldQty:counts[0],mechanical:counts})
      }
    }
    ok(results.length===36,"36 targets")
    return results
  }
  const cert=JSON.parse(read("m_certificates.json")),ev=table(read("markowitz_evidence.csv"))
  const rows=derive(cert,ev)
  // Only after computing the 36 independent targets, open the CSV under review.
  const key=r=>[r.model,r.signal,r.security_id].join(",")
  const expected=map(table(read("expected_targets.csv")).filter(r=>r.model==="M"),key)
  ok(expected.size===rows.length,"output size")
  for(const row of rows) {
    const other=expected.get(key(row))
    ok(other && other.rule_status===row.rule_status && other.target_shares===row.target_shares,key(row)+" output")
  }
  const rejected={}
  function mutate(label,change) {
    const copy=JSON.parse(JSON.stringify(cert)), e=ev.map(r=>({...r}))
    const jan=copy["2020-01-31"].combinations
    change(jan["separate/exact"],e,jan)
    try { derive(copy,e) } catch(err) { rejected[label]=err.message; return }
    throw Error("mutation accepted: "+label)
  }
  mutate("missing row",(_,e)=>e.pop())
  mutate("duplicate",(_,e)=>{e[1]=e[0]})
  mutate("missing combination",(_,e,j)=>{delete j["once/binary64"]})
  mutate("risk sign",c=>{c.risk_multiplier="-"+c.risk_multiplier})
  mutate("name sign",c=>{let v=c.positions["CUSIP.74834L100"];v.name_multiplier="-"+v.name_multiplier})
  mutate("lower sign",c=>{let v=c.positions["CUSIP.018802108"];v.lower_multiplier="-"+v.lower_multiplier})
  mutate("zero slack",c=>{c.positions["CUSIP.713448108"].hold_slack_left="0"})
  mutate("no exit fee",c=>{c.exit_turnover="0"})
  mutate("changed prefix",c=>{c.positions["CUSIP.760759100"].current="0"})
  mutate("false positive tiny weight",c=>{c.positions["CUSIP.018802108"].weight="1/1000000000000000000000000"})
  mutate("two copies of exact",(_,e,j)=>{j["separate/binary64"]=j["separate/exact"]})
  mutate("common gradient shift",c=>{
    // Synthetic perturbation of a free purchase, retaining the claimed gradient sign.
    const v=c.positions["CUSIP.337932107"]
    v.gradient="1/100"
  })
  mutate("wrong covariance",c=>{c.minimum_covariance_pivot="1"})
  mutate("gross",c=>{c.gross_min="1"})
  const step="37/100000", epsilon="1/1000000000000000000000000"
  const x=mul(step,7)
  const boundary=[sub(x,epsilon),x,add(x,epsilon),add(x,step)].map(v=>floor(div(v,step)))
  ok(boundary.join()==="6,7,7,8","half-open cell")
  const holds=rows.filter(r=>r.rule_status==="HOLD")
  return {status:"PASS", verified:rows.length, holds:holds.length,
    zero_lots:rows.filter(r=>r.target_shares==="0").length, combinations:8, gradients:128,
    order:modes, boundary, rejected, rows}
}
if (typeof require !== "undefined" && require.main===module) {
  const fs=require("node:fs"), path=require("node:path")
  const [, , inputs, outputs]=process.argv
  const result=reviewM(name=>fs.readFileSync(path.join(name==="expected_targets.csv"?outputs:inputs,name),"utf8"))
  process.stdout.write(JSON.stringify(result,null,2)+"\n")
}
