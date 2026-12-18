'use strict';
// BigInt fractions. All economic values are in USD. Matrices are row-major.
const data = require('./load.cjs')();
function ok(t, why='invariant') { if (!t) throw Error(why); }
const abs = a => a < 0n ? -a : a;
function gcd(a,b) { while (b) [a,b]=[b,a%b]; return abs(a); }
class Q {
  constructor(n,d=1n) {
    ok(d!==0n, 'zero denominator');
    const g=gcd(n,d)*(d<0n ? -1n : 1n);
    this.n=n/g; this.d=d/g;
  }
  add(t) { const b=F(t); return new Q(this.n*b.d+this.d*b.n,this.d*b.d); }
  sub(t) { const b=F(t); return new Q(this.n*b.d-this.d*b.n,this.d*b.d); }
  mul(t) { const b=F(t); return new Q(this.n*b.n,this.d*b.d); }
  div(t) { const b=F(t); return new Q(this.n*b.d,this.d*b.n); }
  abs() { return new Q(abs(this.n),this.d); }
  cmp(t) { const b=F(t), c=this.n*b.d-this.d*b.n; return c<0n ? -1 : c>0n ? 1 : 0; }
  eq(t) { return !this.cmp(t); }
  toString() { return String(this.n)+(this.d===1n?'':'/'+this.d); }
  toJSON() { return this.toString(); }
}
function F(t) {
  if (t instanceof Q) return t;
  const s=String(t);
  if (s.includes('/')) return new Q(...s.split('/').map(BigInt));
  if (s.includes('.')) return new Q(BigInt(s.replace('.','')),10n**BigInt(s.split('.')[1].length));
  return new Q(BigInt(s));
}
const sum = a => a.reduce((x,y)=>x.add(y),F(0));
const min = (...a)=>a.reduce((x,y)=>x.cmp(y)<=0?x:y);
const max = (...a)=>a.reduce((x,y)=>x.cmp(y)>=0?x:y);
const vec = (...args) => args.map(F);
const [zero,one,r,e,half]=vec(0,1,'1/9','1/100','1/2');
const weights=[r,r.mul(4),r.mul(4)], errors=[zero.sub(e),e];
const dates={A:'2017-03-31',B:'2018-04-30',C:'2020-12-31'};
const methods=['kelly','markowitz'];
const sol='research/algorithm_growth/m05_t2_r12/evidence/';
const profile=JSON.parse(data['research/algorithm_growth/annual_joint_caps/protocol.json']);
const masks=profile.families;
ok(JSON.stringify(masks)===JSON.stringify({series:['pair_12','pair_34'],separated:['pair_13','pair_24']}));
function csv(s) {
  // Both frozen CSVs have no quoted fields with embedded commas or newlines.
  const [head,...lines]=s.trimEnd().split(/\r?\n/).map(x=>x.split(','));
  return lines.map(row=>{
    ok(row.length===head.length);
    return Object.fromEntries(head.map((k,i)=>[k,row[i]]));
  });
}
function inputs(){
  const review=JSON.parse(data[sol+'independent-review.json']);
  const src=JSON.parse(data[sol+'inputs.json']);
  ok(review.inputs_sha256===src.physical_preflight_manifest_sha256 && review.queue_sha256===src.queue_sha256);
  const old=Object.fromEntries(csv(data['M05_U2/classification.csv']).map(x=>[x.key,x]));
  const db={}, hashes=new Map();
  for(const row of csv(data[sol+'t2_status.csv'])){
    const {key,trace_sha256:h,calendar_origin,regime,method,mask}=row;
    const a=review.books[key], b=old[key];
    ok(row.status==='PASS' && a.status==='PASS' && !db[key] && key===[calendar_origin,regime,method,mask].join('/'));
    ok([row.trace_seen_sha256,a.trace_sha256,b.trace_sha256].every(x=>x===h));
    ok(weights[regime].eq(row.regime_weight));
    const [v,eq,w,c,p,fee,turn,loss]=['nav','equity','R','settled_cash','unsettled_sales','fees',
      'turnover_from_fees','loss_after_writeoff'].map(k=>F(row[k+'_usd']));
    for(const [i,name] of ['nav','marked_positions','dividend_receivables','settled_cash','unsettled_sales',
      'fees','turnover','loss_after_writeoff'].entries()) ok([v,eq,w,c,p,fee,turn,loss][i].eq(i===1 ? sum([a.marked_positions_usd,a.locked_cash_value_in_equity_usd,a.locked_economic_value_in_equity_usd]) : a[name+'_usd']),key);
    ok(v.eq(b.nav) && eq.eq(b.E) && fee.eq(b.C) && turn.eq(b.V));
    ok(v.eq(sum([c,p,eq,w])) && w.cmp(0)>=0 && w.eq(F(a.rights_accrued_usd).sub(a.rights_paid_usd)));
    const intercept=F(100000).sub(v).add(eq.div(5)), slope=eq.mul('4/5');
    ok(loss.eq(intercept.add(slope.mul(e)).add(w)) && F(10000).sub(loss).add(w).eq(a.slack_usd) && F(a.slack_usd).eq(row.slack_before_writeoff_usd),key);
    const signature=JSON.stringify([method,v,eq,w]);
    ok(!hashes.has(h)||hashes.get(h)===signature);
    hashes.set(h,signature);
    db[key]={intercept,slope,w};
  }
  ok(Object.keys(db).length===90 && hashes.size===85 && review.pass===90 && Object.keys(old).length===90);
  return db;
}
const db=inputs();
function atoms(cal,fam,delta,flags=[1,1]){
  return methods.map((method,n)=>[0,1,2].flatMap(i=>['base',...masks[fam]].map(mask=>{
    const a=db[[dates[cal],i,method,mask].join('/')];
    return a.intercept.add(a.slope.mul(delta)).add(a.w.mul(flags[n]));
  })));
}
function caps(q){ return [one.sub(q),q.div(2),q.div(2)]; }
function build(q,row){
  const rest=caps(q).map((c,j)=>c.sub(row[j]).div(2));
  return [...row,...rest,...rest];
}
const product=q=>weights.flatMap(w=>caps(q).map(c=>w.mul(c)));
function check(q,p){
  ok(p.length===9 && min(...p).cmp(0)>=0 && sum(p).eq(1),'invalid matrix');
  for(let i=0;i<3;i++){
    ok(sum(p.slice(3*i,3*i+3)).eq(weights[i]),'row');
    ok(sum([p[i],p[3+i],p[6+i]]).eq(caps(q)[i]),'column');
  }
}
function risk(loss,p){
  let mass=zero, cost=zero;
  const tail={};
  for(const i of loss.map((_,j)=>j).sort((a,b)=>loss[b].cmp(loss[a]))){
    const take=min(e.sub(mass),p[i]);
    if (take.n) tail[i]=take;
    cost=cost.add(loss[i].mul(take)); mass=mass.add(p[i]);
    // Do not stop at exact equality. The next positive mass sets the lower quantile.
    if(mass.cmp(e)>0){
      ok(sum(Object.values(tail)).eq(e));
      return {Q:loss[i],ES:cost.div(e),tail};
    }
  }
  throw Error('missing mass');
}
function compare([k,m],q,P,T){
  check(q,P); check(q,T);
  const K=risk(k,P), M=risk(m,T);
  const dif=P.map((a,i)=>a.sub(T[i]).abs()), v=sum(dif).div(2);
  ok(v.cmp(sum(dif.slice(0,3)))>=0);
  return {q,v,P,T,K,M,Q:K.Q.sub(M.Q),ES:K.ES.sub(M.ES)};
}
function probes(a){
  const pts=Array.from(new Set(a.map(String)),F).sort((x,y)=>x.cmp(y));
  return pts.flatMap((x,i)=>i?[x.add(pts[i-1]).div(2),x]:[x]);
}
function extremes(rows){
  const sorted=rows.sort((a,b)=>a[0].cmp(b[0]));
  return [sorted[0],sorted[sorted.length-1]];
}
const knots=[zero,one];
for(let code=0;code<512;code++){
  const [x,y]=[zero,one].map(q=>sum(product(q).filter((_,i)=>code&(1<<i))));
  if(!x.eq(y)){
    const q=e.sub(x).div(y.sub(x));
    if(q.cmp(0)>=0 && q.cmp(1)<=0) knots.push(q);
  }
}
function independent(pair){
  const ds=[...errors];
  for(let policy=0;policy<2;policy++){
    const [lo,hi]=pair.map(x=>x[policy]);
    for(let i=0;i<9;i++) for(let j=0;j<i;j++){
      const l=lo[i].sub(lo[j]), t=hi[i].sub(hi[j]);
      if(l.cmp(0)*t.cmp(0)<0) ds.push(e.mul(l.add(t)).div(l.sub(t)));
    }
  }
  const rows=[];
  for(const d of ds){
    const km=pair[0].map((lo,n)=>lo.map((x,j)=>x.add(pair[1][n][j].sub(x).mul(d.add(e)).div(e.mul(2)))));
    for(const q of probes(knots)){
      const p=product(q);
      rows.push([compare(km,q,p,p).Q,q,d]);
    }
  }
  return extremes(rows);
}
function pure(j,skip=false){
  if(skip) return vec(0,0,r,'4/9',0,0,'1/18','1/4','5/36');
  return build(half,[0,1,2].map(i=>i===j?r:zero));
}
function bounds(cal,fam){
  const out={};
  for(const [label,flags] of Object.entries({full:[1,1],lower:[0,1],upper:[1,0]})){
    const pair=errors.map(d=>atoms(cal,fam,d,flags));
    const all=[],off=[],dom=[],diff=[],cross=[];
    for(const [n,[k,m]] of pair.entries()){
      const x=min(...k.slice(0,3)), y=max(...m);
      for(let j=0;j<3;j++) all.push([k[j].sub(m[j]),errors[n],j]);
      off.push(x.sub(max(...m.slice(3))));
      dom.push(x.sub(max(...k.slice(3))));
      diff.push(min(...m.slice(0,3)).sub(max(...m.slice(3))));
      cross.push([x.sub(y),errors[n],k.indexOf(x),m.indexOf(y)]);
    }
    const common=extremes(all), different=extremes(cross)[0];
    ok(min(...dom).cmp(0)>0 && min(...off).cmp(common[0][0])>=0 && common[0][0].cmp(0)>0);
    ok((min(...diff).cmp(0)>0)===(cal!=='C'||fam!=='series'));
    const record={independent:independent(pair),K0_Kout:min(...dom),K0_Mout:min(...off),
      M0_Mout:min(...diff),common,different};
    for(const [n,[value,d,j]] of common.entries()){
      const p=pure(j,cal==='C'&&fam==='series'&&j===2);
      const s=compare(atoms(cal,fam,d,flags),half,p,p);
      ok(s.Q.eq(value)&&s.ES.eq(value));
      if(label==='full') record[n?'max':'min']=s;
    }
    const [value,d,j,l]=different;
    ok(l<3 && (value.cmp(0)>0)===(cal!=='B'));
    const s=compare(atoms(cal,fam,d,flags),half,pure(j),pure(l));
    ok(s.Q.eq(value)&&s.ES.eq(value));
    if(label==='full') record.unpaired_min=s;
    out[label]=record;
  }
  return out;
}

// B: rows inside the proof are in decreasing loss order. Restore the original
// base, low, high order before completing and evaluating the nine cells.
const restore=x=>[x[1],x[2],x[0]];
const qa=e.mul(2), qb=r.sub(e).mul(2), qc=r.mul(2);
const limits=q=>[min(e,q.div(2)),min(e,max(zero,q.div(2).sub(r).add(e)))];
function bound(q,d,k,m){
  const [H,L]=limits(q), [u,b,l]=k;
  const [g,h,j]=k.map((a,i)=>a.sub(m[i]));
  d=min(d,H);
  if(!L.n){
    return [e.mul(h).add(H.mul(g.sub(h))).sub(d.mul(u.sub(b))),
      [H.sub(d),r.sub(H).add(d),zero],[H,r.sub(H),zero]];
  }
  if(d.cmp(L)>=0){
    return [e.mul(g).sub(L.mul(b.sub(l))).sub(d.mul(u.sub(b))),
      [e.sub(d),d.sub(L),r.sub(e).add(L)],[e,zero,r.sub(e)]];
  }
  return [L.mul(j).add(e.sub(L).mul(g)).sub(d.mul(m[0].sub(m[2]))),
    [e.sub(L),zero,r.sub(e).add(L)],[e.sub(L).add(d),zero,r.sub(e).add(L).sub(d)]];
}
function root(q,k,m){
  const [H,L]=limits(q);
  for(const [a,b] of [[zero,L],[L,H]]){
    const x=bound(q,a,k,m)[0], y=bound(q,b,k,m)[0];
    if(y.cmp(0)<=0) return a.add(b.sub(a).mul(x).div(x.sub(y)));
  }
  return null;
}
function thresholds(fam){
  const pair=errors.map(d=>atoms('B',fam,d));
  const sorted=pair.map(km=>km.map(x=>[x[2],x[0],x[1]]));
  const series=fam==='series';
  ok(JSON.stringify(pair)===JSON.stringify(errors.map(d=>atoms('B',fam,d,[0,0]))));
  for(const [[a,b,c],[x,y,z]] of sorted){
    ok(a.cmp(b)>0 && b.cmp(c)>0 && c.cmp(y)>0 && y.cmp(z)>0 && a.cmp(x)>0 && x.cmp(c)>0);
    ok(b.cmp(x)===(series?1:-1));
    ok(b.sub(y).cmp(a.sub(x))>0 && a.sub(x).cmp(c.sub(z))>0 && c.cmp(z)>0);
  }
  const slopes=sorted[0].map((row,i)=>row.map((a,j)=>sorted[1][i][j].sub(a).div(qa)));
  ok(min(...slopes[0]).cmp(max(...slopes[1]))>0);
  const [k,m]=sorted[0], [a,b,c]=k, [x,y,z]=m;
  const q0=series?qb.add(qa.mul(b.sub(x)).div(b.sub(c))):qa.mul(b.sub(y)).div(x.sub(y));
  const qm=qb.add(qa.mul(a.sub(x)).div(a.sub(c))), vmin=qa.mul(c.sub(z)).div(x.sub(z));
  ok(q0.cmp(0)>0 && q0.cmp(qm)<0 && qm.cmp(qc)<0 && qb.cmp(qm)<0);
  ok(series?q0.cmp(qb)>0:q0.cmp(qa)<0);
  const checks=[], examples={};
  for(const q of probes([zero,one,qa,qb,qc,q0,qm,half])){
    const witness=(u,v)=>compare(pair[0],q,build(q,restore(u)),build(q,restore(v)));
    const [H,L]=limits(q), d0=root(q,k,m);
    const neg=series?q.cmp(qb)>=0:q.cmp(qa)>0;
    ok(!!d0===(q.cmp(q0)>=0));
    if(d0){
      ok(d0.mul(2).cmp(vmin)>=0 && d0.mul(2).eq(vmin)===(q.cmp(qc)>=0));
      ok(d0.eq(L)===q.eq(qm) && d0.eq(H)===q.eq(q0));
    }
    for(const d of probes([zero,L,H,...(d0?[d0]:[])])){
      const [value,u,v]=bound(q,d,k,m), s=witness(u,v);
      ok(s.ES.mul(e).eq(value) && s.v.eq(d.mul(2)) && s.Q.cmp(0)>0);
      ok(value.cmp(0)===(d0?d0.cmp(d):1));
      if(!value.n && [q0,qm,half].some(t=>t.eq(q))) examples['ES_zero_'+q]=s;
    }
    if(neg){
      const j=q.cmp(qb)>=0?2:1, eps=min(q.div(2).sub(e).div(2),F('1/1000000000'));
      const u=[e,zero,zero], v=[e.add(eps),zero,zero];
      u[j]=r.sub(e); v[j]=u[j].sub(eps);
      const s=witness(u,v);
      ok(s.Q.cmp(0)<0 && s.ES.cmp(0)>0 && s.v.eq(eps.mul(2)));
      if(q.eq(series?qb:half)) examples.jump=s;
      if(d0){
        // Keep M high in VaR. Interpolate K in two linear pieces.
        let [value,w]=bound(q,H,k,m), found=false;
        const lo=witness(w,v);
        ok(lo.Q.cmp(0)<0 && lo.ES.mul(e).eq(value) && value.cmp(0)<=0);
        for(const src of [1,2]){
          const move=min(w[src],e.sub(w[0])), next=[...w];
          next[src]=w[src].sub(move); next[0]=w[0].add(move);
          const l=witness(w,v).ES, h=witness(next,v).ES;
          if(l.cmp(0)<=0 && h.cmp(0)>=0){
            const t=l.n?l.div(l.sub(h)):zero;
            const eq=witness(w.map((a,i)=>a.add(next[i].sub(a).mul(t))),v);
            ok(eq.Q.cmp(0)<0 && eq.ES.eq(0));
            found=true;
            break;
          }
          w=next;
        }
        ok(found);
      }
    }
    checks.push([q,neg?'0':'inf',d0?d0.mul(2):'inf',q.cmp(q0)>0,bound(q,H,k,m)[0].div(e)]);
  }
  return {loss_at_minus:sorted[0],slopes,q_first:q0,q_switch:qm,q_plateau:qc,v_min:vmin,checks,examples};
}
function other(){
  const p=vec(r,0,0,'7/36',0,'1/4','7/36','1/4',0);
  const t=[...p.slice(0,3),...p.slice(6),...p.slice(3,6)];
  const same=[p,t].map(m=>compare(atoms('C','series',zero),half,p,m));
  ok(same[0].Q.cmp(same[1].Q)>0);
  const q=F('9/50'), a=product(q);
  const b=a.map((x,i)=>x.add([0,5].includes(i)?'-1/1000000000':[2,3].includes(i)?'1/1000000000':0));
  const cycle=[[a,a],[a,b],[b,b]].map(([x,y])=>compare(atoms('B','separated',zero),q,x,y));
  ok(cycle[0].Q.cmp(0)>0 && cycle[1].Q.cmp(0)<0 && cycle[2].Q.cmp(0)>0);
  const opposite={};
  for(const [fam,q] of [['series',F('21/100')],['separated',F('9/500')]]){
    const s=q.div(2);
    const w=compare(atoms('B',fam,errors[0]),q,build(q,[r.sub(s),s,zero]),build(q,[r.sub(s),zero,s]));
    ok(w.Q.mul(w.ES).cmp(0)<0 && w.v.eq(q));
    opposite[fam]=w;
  }
  return {same,cycle,opposite};
}
const result={};
for(const cal of Object.keys(dates)) for(const fam of Object.keys(masks)){
  const rec=bounds(cal,fam);
  if(cal==='B') rec.threshold=thresholds(fam);
  result[cal+' '+fam]=rec;
}
result.other=other();
const bytes=Object.entries(result).map(([name,value])=>JSON.stringify({name,...value})).join('\n')+'\n';
module.exports={data,ok,F,sum,min,max,zero,one,r,e,half,errors,dates,methods,masks,db,atoms,build,check,compare,probes,caps,product,qa,qb,qc,risk,result};
if(require.main===module) {
const fs=require('node:fs'), path=require('node:path');
const output=path.join(__dirname,'result.jsonl');
if(process.argv[2]==='--emit') fs.writeFileSync(output,bytes);
else if(process.argv[2]!=='--check') throw Error("use --check or --emit");
if(fs.readFileSync(output,'utf8')!==bytes) throw Error('result.jsonl');
console.log('PASS 15 inputs, 90 rows, 85 hashes, six risk comparisons');
console.log('result.jsonl',require('node:crypto').createHash('sha256').update(bytes).digest('hex'));
}
