'use strict';
// Exact replay of the mathematical checks from the three pinned HQ scripts.
// For a native CPython run use native.py.
const {data,ok,F,sum,min,max,zero,one,r,e,half,errors,dates,methods,masks,db,atoms,build,check,compare,probes,caps,product,qa,qb,qc,risk,result}=require('./solve.cjs');
function usd(t){
  const z=t.abs().mul(1000000);
  ok(z.d===1n);
  return (t.cmp(0)<0?'-':'')+String(z.n/1000000n)+'.'+String(z.n%1000000n).padStart(6,'0');
}
function cycle(p,j,eps){
  return p.map((a,i)=>i===j||i===5?a.sub(eps):i===2||i===3+j?a.add(eps):a);
}
function concentrate(j){
  const z=[0,1,2].map(i=>i===j?r:zero), rem=caps(half).map((a,i)=>a.sub(z[i]));
  const t=min(rem[0],r.mul(4)), mid=[t,zero,r.mul(4).sub(t)];
  const p=[...z,...mid,...rem.map((a,i)=>a.sub(mid[i]))];
  check(half,p);
  return p;
}
function coupling(){
  const lines=[], totals=[];
  for(const cal of 'ABC') for(const fam of Object.keys(masks)){
    const c=result[cal+' '+fam], lo=c.lower.common[0], hi=c.upper.common[1];
    const cross=[],outside=[],split=[],pairs=[],negative=[];
    for(const d of errors){
      const [[k,m],[K,M]]=[[0,0],[1,1]].map(flags=>atoms(cal,fam,d,flags));
      cross.push(min(...k.slice(0,3)).sub(max(...M.slice(3))));
      outside.push(min(...m.slice(0,3)).sub(max(...M.slice(3))));
      split.push(min(...k.slice(0,3)).sub(max(...K.slice(3))));
      if(cal==='B') for(const [a,b] of [[k,K],[m,M]]){
        ok(a[2].cmp(b[0])>0 && a[0].cmp(b[1])>0);
      }
    }
    for(let i=0;i<3;i++) for(let j=0;j<3;j++){
      const delta=(d,flags)=>{const [k,m]=atoms(cal,fam,d,flags); return k[i].sub(m[j]);};
      const l=min(...errors.map(d=>delta(d,[0,1]))), u=max(...errors.map(d=>delta(d,[1,0])));
      ok(l.cmp(0)>0 || u.cmp(0)<0);
      if(u.cmp(0)<0) negative.push(10*i+j);
      pairs.push(l);
    }
    ok(negative.join(',')===(cal!=='B'?'':fam==='series'?'12':'2,12'));
    ok(r.cmp(e)>0 && min(...split).cmp(0)>0 && min(...cross).cmp(lo[0])>=0 && lo[0].cmp(0)>0);
    if(cal==='C' && fam==='series') ok(min(...outside).eq('-99.362576'));
    if(cal==='B') ok(min(...outside).cmp(0)>0);
    for(const [n,[x,d,j]] of [lo,hi].entries()){
      const p=concentrate(j);
      for(const flags of [[n,1-n],[1,1]]) ok(compare(atoms(cal,fam,d,flags),half,p,p).Q.eq(x));
    }
    totals.push([lo[0],hi[0],min(...pairs)]);
    lines.push([cal,fam,'min',usd(lo[0]),'max',usd(hi[0]),'K0-Mout',usd(min(...cross)),
                'M0-Mout',usd(min(...outside)),'unmatched min',usd(min(...pairs))].join(' '));
  }
  ok(min(...totals.map(t=>t[0])).eq('363.688889'));
  ok(max(...totals.map(t=>t[1])).eq('3563.260048'));
  ok(min(...totals.map(t=>t[2])).eq('-936.551925'));
  const q=F('9/50'), p=product(q), tiny=one.div(10n**60n);
  ok(p[2].eq(e) && p[0].cmp(e)>0 && p[5].eq('0.04'));
  for(const [i,d] of [errors[0],zero,e].entries()){
    const km=atoms('B','separated',d), base=compare(km,q,p,p);
    ok(base.K.Q.eq(km[0][0]) && base.M.Q.eq(km[1][0]) && base.Q.cmp(0)>0);
    let s,t;
    for(const move of [F('1/25'),one.div(10n**12n),tiny]){
      const alt=cycle(p,0,move);
      s=compare(km,q,p,alt); t=compare(km,q,alt,alt);
      ok(s.v.eq(move.mul(2)) && s.M.Q.eq(km[1][2]) && t.K.Q.eq(km[0][2]) && t.Q.cmp(0)>0);
      ok(s.Q.eq(['-402.562899','-374.983699','-347.404499'][i]));
    }
    lines.push(['B separated cycle',d,usd(base.Q),usd(s.Q),usd(t.Q)].join(' '));
  }
  for(const [fam,first] of [['series',qb],['separated',qa]]){
    const series=fam==='series';
    for(const q of [series?first:first.add(one.div(10n**12n)),half,one]){
      const l=min(r.sub(e),q.div(2)), x=build(q,[r.sub(e).sub(l),l,e]);
      for(const move of [min(x[5],x[1]).div(2),tiny]){
        const y=cycle(x,1,move);
        const s=compare(atoms('B',fam,zero),q,x,y);
        ok(s.v.eq(move.mul(2)) && s.Q.cmp(0)<0);
        if(!series && q.eq(half)) ok(compare(atoms('B',fam,errors[0]),q,x,y).Q.eq('-936.551925'));
      }
    }
    lines.push(['B',fam,'q lower bound',first,series?'included':'excluded'].join(' '));
  }
  ok(compare(atoms('B','separated',errors[0]),half,concentrate(1),concentrate(2)).Q.eq('-936.551925'));
  lines.push('PASS T2 common marginals and coupling checks');
  return lines;
}
function probe(){
  const lines=[];
  for(const cal of 'ABC') for(const fam of Object.keys(masks)){
    if(cal!=='B'){
      const gap=min(...errors.map(d=>{
        const [k,m]=atoms(cal,fam,d,[0,1]);
        return min(...k.slice(0,3)).sub(max(...m));
      }));
      ok(gap.cmp(0)>0);
      lines.push([cal,fam,'separation',usd(gap)].join(' '));
      continue;
    }
    const limits=errors.map(d=>{
      const km=atoms('B',fam,d);
      for(const [i,a] of km.entries()){
        ok(a[2].cmp(a[0])>0 && a[0].cmp(a[1])>0 && a[1].cmp(max(...a.slice(3)))>0);
        ok(a.slice(0,3).every((x,j)=>x.eq(atoms('B',fam,d,[0,0])[i][j])));
      }
      const [k,m]=km, g=k[1].sub(m[1]), span=m[2].sub(m[1]);
      ok(g.eq(min(...k.slice(0,3).map((a,i)=>a.sub(m[i])))) && g.cmp(0)>0 && g.cmp(span)<0);
      return qa.mul(g).div(span);
    });
    const limit=min(...limits);
    ok(limit.eq(limits[0]) && limit.eq(fam==='series'?'473281142/42818930575':'1285998259/111127509200'));
    const p=build(half,[zero,r,zero]), km=atoms('B',fam,errors[0]);
    for(const i of [-1,0,1]){
      const v=limit.add(F(i).div(10n**18n)), s=compare(km,half,p,cycle(p,1,v.div(2)));
      ok(s.v.eq(v) && s.ES.cmp(0)===-i);
    }
    lines.push(['B',fam,'ES threshold',limit,'at q=1/2 delta=-1/100'].join(' '));
    if(fam==='separated'){
      const x=build(half,[zero,r.sub(e),e]);
      for(const eps of [one.div(10n**6n),one.div(10n**50n)]){
        const s=compare(km,half,x,cycle(x,1,eps));
        ok(s.v.eq(eps.mul(2)) && s.Q.eq('-936.551925') && s.ES.cmp(0)>0);
      }
    }
  }
  lines.push('PASS threshold witnesses. No new portfolios.');
  return lines;
}

// Exact JS replay of es_review.py on the authenticated T2 rows.
// The outer loader pins coupling.py and T2. Return the original log lines.
function hqReview(){
  const log=[], emit=(...parts)=>log.push(parts.join(' '));
  const distinct=xs=>Array.from(new Set(xs.map(String)),F);
  const twoT=e.mul(2), twoA=r.mul(2), down=errors[0];
  const expected={
    series:['473281142/42818930575','124051636049/589263257250'],
    separated:['1285998259/111127509200','788892866/49508715775']
  };
  function usd(x){
    const units=x.abs().mul(1000000);
    ok(units.d===1n);
    const digits=units.n.toString().padStart(7,'0');
    return (x.cmp(0)<0?'-':'')+digits.slice(0,-6)+'.'+digits.slice(-6);
  }
  // The stop-loss formula checks the primal split-tail computation independently.
  function es(loss,p){
    return min(...loss.map(u=>u.add(sum(loss.map((x,i)=>
      p[i].mul(max(zero,x.sub(u))))).div(e))));
  }
  function quantile(loss,p){
    return min(...loss.filter(u=>sum(p.filter((_,i)=>loss[i].cmp(u)<=0)).cmp(one.sub(e))>=0));
  }
  function extend(q,high,low){
    const p=build(q,[r.sub(high).sub(low),low,high]);
    check(q,p);
    return p;
  }
  for(const fam of Object.keys(masks)){
    for(const cal of ['A','C']){
      const gaps=[];
      for(const delta of errors){
        const [K,M]=atoms(cal,fam,delta,[0,1]);
        for(const x of K.slice(0,3)) for(const y of M) gaps.push(x.sub(y));
      }
      const floor=min(...gaps);
      ok(floor.cmp(0)>0,'A/C ES floor');
      emit(cal,fam,'unconditional ES lower bound',usd(floor));
    }
    const prefix=dates.B+'/';
    for(const [key,row] of Object.entries(db)) if(key.startsWith(prefix)) ok(row.w.eq(0));
    const [sk,sm]=methods.map(n=>['base',...masks[fam]].map(mask=>
      db[[dates.B,0,n,mask].join('/')].slope));
    ok(min(...sk).cmp(max(...sm))>0);
    for(const delta of errors){
      for(const x of atoms('B',fam,delta)){
        ok(x[2].cmp(x[0])>0 && x[0].cmp(x[1])>0 && x[1].cmp(max(...x.slice(3)))>0);
      }
    }
    const pair=atoms('B',fam,down);
    const [[kb,kl,kh],[mb,ml,mh]]=pair;
    const dl=kl.sub(ml),dbase=kb.sub(mb),dh=kh.sub(mh);
    ok(dl.cmp(0)>0 && dl.cmp(dh)<0 && dh.cmp(dbase)<0 && kl.cmp(mh)<0);
    const threshold=twoT.mul(dl).div(mh.sub(ml));
    function evaluate(q,p,t){
      const s=compare(pair,q,p,t);
      const gap=es(pair[0],p).sub(es(pair[1],t));
      ok(s.ES.eq(gap),'ES dual vs direct');
      return {v:s.v,gap};
    }
    const eps=F('1/1000000000000');
    for(const q of [twoA,half,one]){
      const p=extend(q,zero,r);
      for(const sign of [1,0,-1]){
        const t=threshold.div(2).sub(eps.mul(sign));
        const s=evaluate(q,p,extend(q,t,r.sub(t)));
        ok(s.v.eq(t.mul(2)) && s.gap.eq(dl.sub(t.mul(mh.sub(ml)).div(e))) && s.gap.cmp(0)===sign);
      }
    }
    const u=mh.sub(kl).div(kh.sub(kl)), qmid=r.sub(e.mul(u)).mul(2);
    const qmin=kb.cmp(mh)<0 ? twoT.mul(dbase).div(mh.sub(mb))
      : r.sub(e.mul(mh.sub(kl)).div(kb.sub(kl))).mul(2);
    emit('B',fam,'TV*',threshold,'qmin',qmin,'qmid',qmid);
    ok(threshold.eq(expected[fam][0]) && qmin.eq(expected[fam][1]));
    function portion(a,b){
      if(b.cmp(1)<0) return dbase.sub(dbase.sub(dh).mul(b)).div(kh.sub(kb));
      if(a.cmp(u)<=0) return dl.add(dh.sub(dl).mul(a)).div(mh.sub(ml));
      return dh.sub(one.sub(a).mul(kb.sub(kl))).div(kh.sub(kb));
    }
    const grid=probes([zero,twoT,qmin,r.sub(e).mul(2),qmid,twoA,half,one]);
    let n=0;
    for(const q of grid){
      const h=q.div(2), a=min(one,max(zero,r.sub(h).div(e))), b=min(one,h.div(e));
      const zstar=portion(a,b);
      function verify(z){
        // X and Y are the two cumulative fractions of K's worst e mass.
        const lower=(X,Y)=>dl.add(X.mul(kh.sub(kb))).add(Y.mul(kb.sub(kl)))
          .sub(min(b,X.add(z)).mul(mh.sub(mb))).sub(min(one,Y.add(z)).mul(mb.sub(ml)));
        const cuts=distinct([zero,one,a,b,b.sub(z),one.sub(z)]);
        const values=[];
        for(const X of cuts) for(const Y of cuts){
          if(X.cmp(0)>=0 && X.cmp(b)<=0 && Y.cmp(a)>=0 && Y.cmp(1)<=0 && X.cmp(Y)<=0)
            values.push(lower(X,Y));
        }
        const value=min(...values), X=min(a,max(zero,b.sub(z)));
        ok(value.eq(lower(X,a)),'polygon minimum');
        const p=extend(q,X.mul(e),a.eq(1)?zero:r.sub(a.mul(e)));
        const t=extend(q,min(b,X.add(z)).mul(e),a.eq(1)?zero:r.sub(min(one,a.add(z)).mul(e)));
        const s=evaluate(q,p,t);
        ok(s.v.cmp(twoT.mul(z))<=0 && s.gap.eq(value),'ES witness');
        ok((value.cmp(0)<=0)===(q.cmp(qmin)>=0 && z.cmp(zstar)>=0),'fixed-q sign');
        return value;
      }
      const step=F('1/10000000000');
      const critical=distinct([zero,one,b,one.sub(a),F(2),zstar.sub(step),zstar,zstar.add(step)]);
      for(const z of critical) if(z.cmp(0)>=0){ verify(z); n++; }
      if(q.cmp(qmin)>=0){
        ok(verify(zstar).eq(0));
        ok(zstar.mul(twoT).eq(threshold)===(q.cmp(twoA)>=0));
      }
    }
    ok(grid.length===15 && n===94);
    emit('q and TV checks',n);
    const sep=fam==='separated', q=F(sep?'9/500':'21/100');
    const p=extend(q,zero,sep?zero:q.div(2)), t=extend(q,q.div(2),zero);
    const vg=quantile(pair[0],p).sub(quantile(pair[1],t)), s=evaluate(q,p,t);
    ok(vg.mul(s.gap).cmp(0)<0);
    emit('B',fam,'q',q,'TV',s.v,'VaR gap',vg,'ES gap',s.gap);
  }
  emit('PASS global bounds, boundary probes and opposing risk signs');
  return log;
}

const answer=[coupling(),probe(),hqReview()];
for(const [i,name] of [[0,'coupling.txt'],[2,'es_review.txt']]){
  ok(answer[i].join('\n')+'\n'===data['research/hq_reviews/r13/'+name],name);
}
for(const lines of answer) for(const line of lines) console.log(line);
