// P37-B3 independent reviewer. Run with Node.js or evaluate as one expression in V8.
// Fixed synthetic inputs from P37_B2/independent.py at 389fa99a707a876f89c303d5f983d2433b7dad94.
// No file access, imports, random draws or market inputs. Scores and thresholds use BigInt.
(() => {
  "use strict";
  const log=[];
  const text=value=>log.push(JSON.stringify(value));
  function requireTrue(ok,label) {if(!ok) throw Error(label);}
  function order(p,q) {
    // Entries [T, R, lots]. A smaller sorting key wins.
    if(p[0]!==q[0])return p[0]>q[0]?-1:1;
    if(p[1]!==q[1])return p[1]<q[1]?-1:1;
    return p[2]<q[2]?-1:p[2]>q[2]?1:0;
  }
  requireTrue(order([301,315,"1"],[300,310,"0"])<0,"T");
  requireTrue(order([300,310,"1"],[300,315,"0"])<0,"R");
  requireTrue(order([300,310,"0"],[300,310,"1"])<0,"lots");
  const oracle=(fixture, display) => {
    const scale=10n**9n, K=10003n, abs=x=>x<0n?-x:x, gcd=(x,y)=> y===0n?abs(x):gcd(y,x%y);
    const rat=(x,y=1n)=>{if(!y)throw "zero denominator";const k=gcd(x,y)*(y<0n?-1n:1n);return [x/k,y/k]};
    const fmt=([n,d])=>d===1n?n+"":n+"/"+d;
    // Numeric ID order 00C,01D,02Z,03A,04B. X in USD. Y denotes P21 in cents.
    // The extra tie fixture uses A=(101,102.57), B=(101.52,101).
    // In the log values and active masks follow [CDA,CDB]. "ZB" means both minimize, Z first.
    const names="CDZAB", masks="-"+names;
    const X=(fixture==="-"?[106n,104n]:[104n,106n]);
    const Y=fixture==="tie"?[[10003n,10003n],[10003n,10003n],[8000n,9800n],[10100n,10257n],[10152n,10100n]]:[[10003n,10003n],[10003n,10003n],[8000n,9800n],[10200n,9600n],[9600n,10600n]];
    function direct(i,t) {
      // Return scaled H+t(J-H), multiply by t's denominator.
      let all=0n, filled=0n, gain=0n, got=0n;
      for (let s=0;s<2;s++)for (let u=0;u<2;u++){
        const first=i<2?100n:X[s], terminal=Y[i][s]*(i<2?100n:X[u]), net=terminal-K*first;
        all+=first;gain+=net;
        if(first<=105n){filled+=first;got+=net;}
      }
      const [n,d]=t,w=((d-n)*filled*gain+n*all*got)*scale, den=40000n*all;
      if(w%den)throw "inexact scaling";
      return w/den;
    }
    // Enumerate all binary quantities. Mark in USD, full reserve in 1/10000 USD.
    const bits=q=>[...names].map(c=>q.includes(c)?"1":"0").join("");
    const key=q=>[q.length*100,BigInt(q.length)*105n*K,bits(q)];
    const raw=Array.from({length:32},(_,i)=>[...names].filter((c,j)=>i&(1<<j)).join(""));
    const ref=raw.filter(q=>key(q)[0]<=375).sort((a,b)=>b.length-a.length||(bits(a)<bits(b)?1:bits(a)>bits(b)?-1:0))[0];
    const group=(q,g)=>100*[...q].filter(c=>g.includes(c)).length;
    const candidates=raw.filter(q=>{
      const [v,reserve]=key(q);
      return v>=294&&v<=300&&reserve<=100000n*10000n&&
        ["CD","ZAB"].every(g=>Math.abs(group(q,g)-group(ref,g))<=6);
    });
    const distance=q=>[...names].filter(c=>q.includes(c)!==ref.includes(c)).length;
    const control=candidates.sort((a,b)=>distance(a)-distance(b)||order(key(a),key(b)))[0];
    requireTrue(control===ref&&control==="CDZ"&&candidates.length===3&&
      candidates.every(q=>key(q)[0]===300&&key(q)[1]===3150945n),"single common bucket");
    // Two equally weighted P21 observations, ddof=1, normalized to T=300 USD.
    const numerator=q=>[...q].reduce((z,c)=>z+Y[names.indexOf(c)][0]-Y[names.indexOf(c)][1],0n)**2n;
    const denominator=2n*30000n**2n;
    const PACKS=candidates.filter(q=>(numerator(control)-numerator(q))*10n**15n>denominator).sort();
    requireTrue(PACKS.join()==="CDA,CDB","variance");
    text({fixture,control,nominal:300,reserve:"315.0945",risk:[control,...PACKS].map(q=>[q,fmt(rat(numerator(q),denominator))])});
    function score(q,m,t) {
      let diff=0n;
      for(let i=0;i<5;i++){
        const c=names[i];if(c===m)continue;
        if(q.includes(c))diff+=direct(i,t);
        if(control.includes(c))diff-=direct(i,t);
      }
      return diff;
    }
    const inspect=t=>{
      let active=[],eligible=[],band=[],top=null,scores={};
      for(let q of PACKS){
        const values=[...masks].map(m=>score(q,m,t));
        let smallest=values.reduce((a,b)=>a<b?a:b);
        active.push([...masks].filter((m,i)=>values[i]===smallest).join(""));
        if(smallest>t[1]){
          eligible.push(q);
          if(top===null||smallest>top)top=smallest;
        }
        scores[q]=smallest;
      }
      band=eligible.filter(q=>top-scores[q]<=t[1]);
      let leaders=eligible.filter(q=>top===scores[q]);
      let winner=[...band].sort((a,b)=>order(key(a),key(b)))[0]||ref;
      return {active,eligible,leaders,band,winner,values:Object.values(scores).map(n=>fmt(rat(n,t[1]*scale)))};
    };
    const Z=rat(0n), O=rat(1n), cuts=new Map([["0",Z],["1",O]]);
    // Overrefine by every observed value compared to every other, or zero, at all three levels.
    const evaluate=t=>[0n,...PACKS.flatMap(q=>[...masks].map(m=>score(q,m,t)))], e=evaluate(Z),f=evaluate(O);
    for(let i=0;i<e.length;i++)for(let j=0;j<i;j++)for(let k=-1n;k<=1n;k++){
      const l=e[i]-e[j]-k, r=f[i]-f[j]-k;
      if(l*r>=0n)continue;const t=rat(l,l-r);cuts.set(fmt(t),t);
    }
    const nodes=[...cuts.values()].sort(([a,b],[c,d])=>a*d<b*c?-1:a*d>b*c?1:0);
    let tests=[],last="";
    for(let i=0;i<nodes.length;i++){
      const [a,b]=nodes[i];let probes=[nodes[i]];
      if(i+1<nodes.length){let [c,d]=nodes[i+1]; probes.push(rat(a+c,b+d),rat(a*d+b*c,2n*b*d),rat(a+2n*c,b+2n*d));}
      let local=null;
      for(let t of probes){
        const out=inspect(t),key=JSON.stringify({...out,values:undefined});
        if(t!==nodes[i]){
          if(local!==null&&local!==key)throw "unstable interior";
          local=key;
        }
        // The following tests do not generate cuts. They compare predictions with direct enumeration.
        const [n,d]=t;
        let predicted, expected="Z,Z";
        if(fixture==="+"){
          predicted=n*2120000000n<d*504399999n?"CDB":n*2070000000n>d*535600001n?"CDA":"CDZ";
        } else if(fixture==="-"){
          predicted="CDB";
          const r=n*10375n-d*6539n;
          expected=r<0n?"Z,Z":r===0n?"Z,ZB":"Z,B";
        } else {
          predicted=n*546000000n<d*272999999n?"CDA":"CDB";
          const gap=abs(2n*n-d)*273000000n;
          requireTrue(out.band.length===(gap<=d?2:1),"inclusive tie band");
        }
        requireTrue(predicted===out.winner&&expected===out.active.join(),"boundary or interior "+fixture+" "+fmt(t));
        tests.push([fmt(t),out]);
        if(display&&(t===nodes[i]||t===probes[1]||last!==key))text([fixture,t===nodes[i]?"point":"inside",fmt(t),out]);
        last=key;
      }
    }
    requireTrue(new Set(tests.map(p=>p[0])).size===tests.length,"distinct probes");
    return {events:nodes.map(fmt),tests:tests.length,quarter:inspect(rat(1n,4n)),half:inspect(rat(1n,2n)),last:inspect(O),hj:[...names].map((c,i)=>[c,...[Z,O].map(t=>fmt(rat(direct(i,t),scale)))])};
  };
  const plus=oracle("+",true);
  text(plus);
  requireTrue(plus.quarter.winner==="CDZ"&&plus.quarter.values.join()==="-181/10000,-16/625","one quarter");
  const minus=oracle("-",true);
  text(minus);
  const tie=oracle("tie",true);
  text(tie);
  requireTrue(tie.half.winner==="CDB"&&tie.half.values.join()==="961/1000,961/1000","positive tie");
  text("OK. Boundaries + three distinct interior probes per interval. One interior probe printed per interval.");
  const report=log.join("\n")+"\n";
  if(typeof console!=="undefined"&&typeof console.log==="function")console.log(report.slice(0,-1));
  return report;
})()
