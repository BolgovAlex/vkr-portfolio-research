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

function recheck(raw,sha){
  const [u,v,f,one,tick] = ["1/10","4/5","3/10000","1","0."+"0".repeat(43)+"1"].map(frac);
  const ov=(l,h,a,b)=>cmp(l,b)<=0&&cmp(a,h)<=0;
  let cases=0, coords=0,moving=0,zeroCount=0,holdCount=0,exitCount=0;
  const plus3=(a,b,c)=>plus(plus(a,b),c);
  const fails=[];
  for(const key of Object.keys(raw).filter(x=>x.endsWith(".json"))) {
    const {state:s,cases:rows,matrices}=JSON.parse(raw[key]);
    const rem=Object.values(s.positions).reduce((a,p)=>plus(a,mul(frac(p.held),frac(p.price))),zero);
    req(eq(plus(rem,plus3(frac(s.available_usd),frac(s.unsettled_usd),frac(s.claims_usd))),frac(s.nav_usd)),"NAV "+key);
    req(s.branch===(s.model==="B"?"boosted_standard":"historical_standard")&&
        s.forecast===(s.model==="B"?"boosted_market":"history"),"identity "+key);
    req(Object.keys(matrices).sort().join()==="once,separate","matrix count");
    for(const c of rows) {
      ++cases;
      const label=key+"/"+c.rounding+"/"+c.current;
      const want=(ok,msg)=>{if(!ok)fails.push(label+":"+msg)};
      const inc=c.inclusion, cap=c.face.filter(k=>k.startsWith("upper")).length;
      const ys=c.face.map((v,j)=>["hold","zero"].includes(v)?null:j).filter(k=>k!==null);
      want(c.stage==="complete"&&c.rank_minor.length===16&&c.rank_minor.every(r=>r.pivot!==0),"rank");
      want(["x","x_bounds","face","beta","beta_bounds","gradient_bounds"].every(k=>c[k].length===16),"length");
      const matrix=matrices[c.rounding], bytes=new Uint8Array(960*8), view=new DataView(bytes.buffer);
      want(matrix.length===60&&matrix.every(r=>r.length===16),"shape");
      matrix.flat().forEach((a,j)=>view.setFloat64(j*8,a,true));
      want(sha(Array.from(bytes))===c.sha256,"matrix sha");
      const [a0,a1]=c.after_fee.map(frac),[h0,h1]=c.h_bounds.map(frac);
      const [q0,q1]=c.q_bounds.map(frac), [la,lb]=c.lambda_bounds.map(frac);
      want(c.dependent_total===(cap===8&&c.face.filter(l=>l==="zero").length===8),"dependence");
      if(c.dependent_total) {
        const [dl,dr]=c.dual_window.map(frac); want(cmp(dl,la)<0&&cmp(lb,dr)<0,"dual_window");
      }
      want(inc.dimension===c.free_indices.length&&[...c.pivot_indices,...c.free_indices].sort((a,b)=>a-b).join()===ys.join(),"faces");
      want(inc.dimension?cmp(frac(inc.lipschitz_upper),zero)>=0&&cmp(frac(inc.lipschitz_upper),one)<0&&
        cmp(frac(inc.inclusion_slack_lower),zero)>0:inc.exact_point===true,"inclusion");
      want(cmp(a0,zero)>0&&cmp(a0,a1)<=0&&cmp(a1,one)<=0&&cmp(q0,zero)>0&&cmp(frac(c.min_gross_lower),zero)>0,"capital");
      for(const [name,face] of [["margin","hold"],["zero_slack","zero"]]) {
        want(Object.keys(c[name]).sort().join()===s.ids.filter((k,j)=>c.face[j]===face).sort().join(),name);
      }
      let x0=zero,x1=zero,t0=zero,t1=zero,e=zero,b0=zero,b1=zero;
      for(const [j,w] of c.current_weights.map(frac).entries()){
        if(j>=16){++exitCount; e=plus(e,w);continue;}
        ++coords;
        let [l,r]=c.x_bounds[j].map(frac);
        const [bl,bh]=c.beta_bounds[j].map(frac),[g0,g1]=c.gradient_bounds[j].map(frac);
        const id=s.ids[j],tag=c.face[j];
        want(inside(frac(c.x[j]),[l,r]),id+" x center");
        want(inside(frac(c.beta[j]),[bl,bh])&&cmp(bl,zero)>=0,id+" beta center");
        want(tag.startsWith("upper")?cmp(bl,zero)>0&&ov(l,r,mul(u,a0),mul(u,a1)):
          eq(bh,zero)&&cmp(r,mul(u,a0))<0,id+" cap");
        b0=plus(b0,bl);b1=plus(b1,bh);
        const d0=sub(sub(g0,lb),bh),d1=sub(sub(g1,la),bl);
        if(tag==="hold"){
          ++holdCount;
          want(cmp(l,zero)>0&&inside(w,[l,r])&&eq(frac(c.margin[id]),sub(h0,max(abs(d0),abs(d1))))&&cmp(h0,max(abs(d0),abs(d1)))>0,id+" kink");
          l=r=w;
        }else if(tag==="zero"){
          ++zeroCount;
          const lower=sub(eq(w,zero)?h0:sub(zero,h1),d1);
          want(eq(r,zero)&&cmp(lower,zero)>0&&cmp(abs(sub(frac(c.zero_slack[id]),lower)),tick)<=0,id+" zero");
        }else{
          ++moving;
          want(tag.endsWith("buy")?ov(d0,d1,h0,h1):ov(d0,d1,sub(zero,h1),sub(zero,h0)),id+" KKT");
        }
        x0=plus(x0,l);x1=plus(x1,r);t0=plus(t0,max(zero,max(sub(l,w),sub(w,r))));t1=plus(t1,max(abs(sub(l,w)),abs(sub(r,w))));
      }
      const [p,q]=c.turnover.map(frac);
      want(cmp(abs(sub(frac(c.exit_weight),e)),tick)<=0,"exit");
      want(ov(p,q,plus(t0,e),plus(t1,e))&&ov(a0,a1,sub(one,mul(f,q)),sub(one,mul(f,p))),"turnover");
      want(ov(x0,x1,mul(v,a0),mul(v,a1)),"active total");
      want(ov(h0,h1,mul(f,plus3(q0,mul(v,la),mul(u,b0))),mul(f,plus3(q1,mul(v,lb),mul(u,b1)))),"derivative");
    }
  }
  return {cases,coords,moving,zeroCount,holdCount,exitCount,fails}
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
const summary=recheck(raw,arr=>createHash("sha256").update(Uint8Array.from(arr)).digest("hex"));
req(!summary.fails.length,JSON.stringify(summary.fails));
console.log(JSON.stringify(summary,null,2));
