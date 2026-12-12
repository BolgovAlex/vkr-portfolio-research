// P37-B4, independent synthetic replay for dc0ebdcf60b089c9cee61d10ff5e39c65c601d43.
// Run node P37_B4/reviewer.js or evaluate the entire expression in V8.
// Deterministic. No external files. All grid arithmetic uses small exact integers.
// A rank is the position in the fixed J1 order (-T,R,lots), with 0 the best.
(() => {
  "use strict";
  const logs = [];
  function check(condition, message) { if (!condition) throw Error(message); }
  const emit = obj => logs.push(JSON.stringify(obj));
  // A candidate is admitted and no alternative beats it by more than e.
  // This checks the point rule directly without building any interval summary.
  function point(scores, rank, e) {
    let win = -1;
    outer: for (let i=0; i<scores.length; ++i) {
      if (scores[i] <= e || (win>=0 && rank[i] > rank[win])) continue;
      for (const x of scores) if (x-scores[i] > e) continue outer;
      win = i;
    }
    return win;  // -1 is the fallback flag, not a row ID
  }
  // Independent implementation of the two scans. Equal maxima need two IDs.
  function scan(L, U, rank, e) {
    let A = -Infinity, first = -1, next = -1;
    for (let i=0; i<L.length; ++i) {
      if (L[i]>A) A=L[i];
      if (first<0 || U[i]>=U[first]) { next=first; first=i; }
      else if (next<0 || U[i]>=U[next]) next=i;
    }
    if (A<=e) return [-1, first>=0 && U[first]>e ? first : -1];
    let w=-1, b=-1;
    for (let i=0; i<L.length; ++i) {
      if (L[i]>e && L[i]>=A-e && (w<0 || rank[i]<rank[w])) w=i;
      if (U[i]>e && U[i]>=A-e && (b<0 || rank[i]<rank[b])) b=i;
    }
    if (b!==w) return [w,b];
    const other=first===w ? next : first;
    return [w,other>=0 && U[other]>L[w]+e ? other : -1];
  }
  function grid(label, ends, denominator, interior, maxN, reorder) {
    const e=denominator*interior;
    const axes=[];
    for (const a of ends) for (const b of ends) if (b>=a) {
      const values=[a*interior];
      if (a!==b) for(let j=1; j<=interior; ++j) values.push((interior-j)*a+j*b);
      axes.push(values);
    }
    let boxes=0, probes=0, corners=0, stableS=0, stableW=0, witnesses=0;
    for (let n=0; n<=maxN; ++n) {
      const rows=[], L=[], U=[], ranks=[], scores=[];
      function testBox() {
        ++boxes;
        for (let i=0; i<n; ++i) {
          ranks[i]=reorder ? (n-1-i+boxes)%n : i;
          L[i]=rows[i][0];
          U[i]=rows[i].at(-1);
        }
        const [w,q]=scan(L,U,ranks,e);
        check(point(L,ranks,e)===w,"lower vertex");
        let change=false, cornerChange=false;
        function visit(i, isCorner) {
          if (i===n) {
            ++probes;
            if (isCorner) ++corners;
            if (point(scores,ranks,e)!==w) {
              change=true;
              if (isCorner) cornerChange=true;
            }
            return;
          }
          for (const x of rows[i]) {
            scores[i]=x;
            visit(i+1, isCorner && (x===L[i] || x===U[i]));
          }
        }
        visit(0,true);
        check(change===cornerChange && change===(q>=0),"classification");
        if (q>=0) {
          const alt=L.slice();
          alt[q]=U[q];
          check(U[q]>L[q] && point(alt,ranks,e)!==w,"lifted endpoint");
          ++witnesses;
        } else if (w<0) ++stableS;
        else ++stableW;
      }
      function add(i) {
        if(i===n) return testBox();
        for (const a of axes) {rows[i]=a; add(i+1);}
      }
      add(0);
    }
    if (label==="HQ") check([boxes,probes,corners,stableS,stableW,witnesses].join()===
        "54241,1544761,406901,121,19818,34302","HQ counts");
    emit({label,ends,denominator,interiorDivisions:interior,maxN,reorder,boxes,probes,corners,stableS,stableW,witnesses});
  }
  grid("HQ",[-1,1,2,3,4],1,2,4,false);
  grid("sevenths",[-7,6,7,8,14,15,21,22],7,3,3,true);
  check(point([7,14],[0,1],7)===1 && point([8,15],[0,1],7)===0 &&
        point([8,16],[0,1],7)===1 && point([8,15,22],[0,1,2],7)===1,"threshold, band, chain");
  check(scan([11,11],[33,33],[0,1],7).join()==="0,1","second equal maximum");
  check(scan([11,11],[33,18],[0,1],7).join()==="0,-1","own high");
  check(scan([7,15],[8,15],[0,1],7).join()==="1,0","better at equality");
  emit("Empty and singleton lists, degenerate intervals, equal scores, strict admission, inclusive band, fixed priorities, own wide interval and equal maxima OK");
  // Lexicographic J1 keys [T,R,...lots]. Compare pairs that differ at each tier.
  function order(a,b) {
    if (a[0]!==b[0]) return b[0]-a[0];
    for (let k=1; k<a.length; ++k) if (a[k]!==b[k]) return a[k]-b[k];
    return 0;
  }
  for(const [a,b] of [
    [[300,300,0,1],[301,320,1,0]],
    [[300,320,0,1],[300,310,1,0]],
    [[300,310,1,0],[300,310,0,1]]]) {
    const rank = order(a,b)>0 ? [1,0] : [0,1];
    check(point([11,11],rank,7)===1 && scan([11,11],[11,11],rank,7)[0]===1,"T, R, lots");
  }
  // Explicit cancellation of a single common name. The first minimum is canonical.
  function mask(d) {
    let val=Infinity, id;
    for (let m=-1; m<d.length; ++m) {
      let sum=0;
      for (let i=0; i<d.length; ++i) if(i!==m) sum+=d[i];
      if (sum<val) {val=sum; id=m;}
    }
    return [val,id];
  }
  check(mask([-2,0,-1]).join()==="-3,-1" && mask([3,3,-1]).join()==="2,0","tie and no mask");
  const values=[[-4,3],[1,8],[-1,2],[-2,5]];
  let signedCases=0;
  for(let seed=0; seed<625; ++seed) {
    const delta=values.map((_,i)=>Math.floor(seed/(5**i))%5-2);
    const interval=values.map(([a,b],i)=>[a*delta[i],b*delta[i]].sort((x,y)=>x-y));
    const bounds=[0,1].map(j=>{
      const d=interval.map(row=>row[j]);
      return d.reduce((s,x)=>s+x,0)-Math.max(0,...d);
    });
    let lo=Infinity, hi=-Infinity;
    for(let bits=0; bits<16; ++bits) {
      const [v]=mask(values.map((pair,i)=>delta[i]*pair[(bits>>i)&1]));
      if (v<lo) lo=v;
      if (v>hi) hi=v;
    }
    check(lo===bounds[0] && hi===bounds[1],"signed projections");
    ++signedCases;
  }
  // Common parameter x in [1/2,2] in units of 1/200 USD. Everything
  // is far above e, so the exact threshold can be represented in 1e-9 USD.
  const dollars=z=>z*5000000;
  let maskSwitches=0, previous=-1;
  for (let x=100; x<=400; ++x) {
    const [a]=mask([0,0,x,200,0]), [b,id]=mask([0,0,x,0,300]);
    check(a===Math.min(x,200) && b===Math.min(x,300),"shared Z");
    check(point([dollars(a),dollars(b)],[1,0],1)===1,"CDB always wins");
    if (previous!==-1 && previous!==id) ++maskSwitches;
    previous=id;
  }
  check(maskSwitches===1 && point([dollars(200),dollars(100)],[1,0],1)===0,"infeasible corner");
  check(mask([0,2])[0]===0 && mask([1,1])[0]===1 && mask([2,0])[0]===0,"interior maximum");
  emit({signedCases,dependentProbes:301,maskSwitches,winner:"CDB",unreachableCornerWinner:"CDA"});
  // Nonnegative finite binary64 as an exact integer times 2^-1074.
  const view=new DataView(new ArrayBuffer(8));
  function scaled(x) {
    check(x>=0 && Number.isFinite(x),"nonnegative finite");
    view.setFloat64(0,x);
    const raw=view.getBigUint64(0), expo=raw>>52n, mant=raw%2n**52n;
    return expo===0n ? mant : (2n**52n+mant)<<(expo-1n);
  }
  const ef=1e-9, E=scaled(ef), one=1n<<1074n, billion=1000000000n, h=2**-82;
  check(E*billion>one && E===4835703278458517n*(1n<<992n),"binary threshold above e");
  check(scaled(ef+h)-E===(1n<<992n),"one ULP");
  check(point([E*billion],[0],one)===0 && point([ef],[0],ef)===-1,"threshold alone");
  check(point([3n,4n],[0,1],1n)===0 && point([3e-9,4e-9],[0,1],ef)===1,"band rounding");
  const lo=1.0000000000000005e-9, hi=2.0000000000000005e-9;
  check(scaled(hi)-scaled(lo)===E && point([lo,hi],[0,1],ef)===0 &&
        point([lo,hi].map(x=>scaled(x)*billion),[0,1],one)===1,"opposite band effect");
  let gapChecks=0;
  const bases=[ef+h, ef+2*h, 2*ef, 3*ef, 4*ef, 2**-10, 1, 2**22, 2**23, 2**24, 2**25, 2**80, 2**999];
  for(let k=1; k<=128; ++k) bases.push(ef+k*h);
  for(const a of bases) for(let j=-64; j<=64; ++j) {
    const b=a+ef+j*h;
    if (b<a) continue;
    check((b-a<=ef)===(scaled(b)-scaled(a)<=E),"stored-score gap");
    ++gapChecks;
  }
  emit({gapChecks,"machineThreshold":"4835703278458517/2^82",thresholdOnly:"changes admission",band:"both directions"});
  // Agreement can be certified only for two known, identical choices with
  // fallback treated as a distinct choice. null means absent or ambiguous.
  function agreement(a,b) { return a!==null && a===b ? a : "UNKNOWN"; }
  check(agreement(null,0)==="UNKNOWN" && agreement(0,null)==="UNKNOWN" &&
        agreement(null,null)==="UNKNOWN" && agreement(-1,-1)===-1 && agreement(0,0)===0,"agreement");
  // Check B3 using rational coefficients in 1/10000 USD. For a finite
  // two-term sum, ordinary binary64 addition is rounded once as in this A2 case.
  for (const [n,d,k] of [[504399999n,2120000000n,0],[535600001n,2070000000n,1]]) {
    const truth=[5044n*d-21200n*n,20700n*n-5356n*d].map(x=>x*100000n);
    check(truth[k]===d && truth[1-k]<0n && point(truth,[0,1],d)===-1,"B3 exact S");
    const t=Number(n)/Number(d), z=5.7356+4.28*t;
    const terms=[0.5044-2.12*t,2.07*t-0.5356], stored=terms.map(x=>(z+x)-z);
    const x=terms[k], err=scaled(z+x)-scaled(z)-scaled(x);
    check(err===(1n<<BigInt(1074-52-k)) && scaled(stored[k])===scaled(z+x)-scaled(z),"sum and subtraction");
    check(x<ef && stored[k]>ef && point(stored,[0,1],ef)===k,"B3 rounded candidate");
    const verdict=agreement(point(truth,[0,1],d),point(stored,[0,1],ef));
    check(verdict==="UNKNOWN","disagreement");
    emit({t:n+"/"+d,exact:"S",term:x,stored:stored[k],sumError:"2^-"+(52+k),rounded:k===0?"CDB":"CDA",agreement:verdict});
  }
  const peak=2**-31-2**-84, small=6447604371278023*2**-84;
  const total=Number(scaled(peak)/2n**990n+3n*scaled(small)/2n**990n)*2**-84;
  check(scaled(total)===scaled(peak)+3n*scaled(small) && total-peak===ef &&
        3n*scaled(small)-E===2n**990n,"subtraction alone");
  emit("Exact sum, final subtraction error -2^-84 USD. Independent synthetic checks passed.");
  const report=logs.join("\n")+"\n";
  if(typeof console!=="undefined" && typeof console.log==="function") console.log(report.slice(0,-1));
  return report;
})()
