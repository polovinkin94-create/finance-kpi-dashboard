"use strict";
let scopes=[], view=null, privacy=false, selectedMetric=null, offset=0, activeLoad=0, activeDrill=0;
const $=s=>document.getElementById(s);
const colors={revenue:"#3277bb",cogs:"#d78032",cash:"#0f8b83",ar:"#3277bb",ap:"#d78032",gross_margin:"#0f8b83",net_margin:"#7858b0"};
const names={revenue:"Revenue",cogs:"Cost of revenue",gross_profit:"Gross profit",gross_margin:"Gross margin",net_income:"Net income",net_margin:"Net margin",opex:"Operating expenses",other_income:"Other income",other_expense:"Other expense",cash:"Cash",ar:"Accounts receivable",ap:"Accounts payable",current_assets:"Current assets",current_liabilities:"Current liabilities",current_ratio:"Current ratio",total_assets:"Total assets",total_liabilities:"Total liabilities",total_equity:"Total equity"};
const profitCards=["revenue","cogs","gross_profit","gross_margin","opex","net_income","net_margin","other_expense"];
const liquidityCards=["cash","ar","ap","current_ratio","current_assets","current_liabilities","total_assets","total_liabilities"];
const derived=new Set(["gross_profit","gross_margin","net_margin","current_ratio"]);
const ratios=new Set(["gross_margin","net_margin","current_ratio"]);
async function get(path){let r=await fetch(path,{cache:"no-store"});if(!r.ok)throw Error("The requested warehouse view is unavailable.");return r.json();}
function param(obj){return new URLSearchParams(obj).toString();}
function showError(msg){$("error").hidden=!msg;$("error").textContent=msg||"";}
function option(val,label){const o=document.createElement("option");o.value=val;o.textContent=label;return o;}
function populateEntities(){let list=[...new Set(scopes.map(s=>s.entity))];$("entity").replaceChildren(...list.map(x=>option(x,x)));}
function populatePeriods(){let current=$("period").value;let found=scopes.filter(s=>s.entity===$("entity").value);$("period").replaceChildren(...found.map(s=>option(s.period,s.period+" · "+s.currency)));if(found.some(s=>s.period===current))$("period").value=current;}
function currency(value,code,compact=false){
  if(value===null||value===undefined)return "—";if(privacy)return "Hidden";
  if(compact)return new Intl.NumberFormat("en-US",{style:"currency",currency:code,notation:"compact",maximumFractionDigits:1}).format(Number(value));
  const parts=String(value).replace(/^-/,"").split(".");
  const sign=String(value).startsWith("-")?"−":"";
  return sign+code+" "+new Intl.NumberFormat("en-US",{useGrouping:true}).format(BigInt(parts[0]))+"."+(parts[1]||"").padEnd(2,"0");
}
function percentage(v){return v===null||v===undefined?"—":new Intl.NumberFormat(undefined,{style:"percent",maximumFractionDigits:1}).format(Number(v));}
function valueFor(key,point){return point.metrics?.[key]??point[key];}
function cardCaption(key){if(key==="revenue"||key==="net_income"){const k=key+"_growth";return "MoM "+percentage(view.comparisons.mom[k])+" · YoY "+percentage(view.comparisons.yoy[k]);}
  if(key==="gross_margin")return "Gross profit / revenue";
  if(key==="net_margin")return "Net income / revenue";
  if(key==="gross_profit")return "Revenue less cost of revenue";
  if(key==="current_ratio")return "Current assets / current liabilities";
  return derived.has(key)?"Calculated from snapshot":"View source details";
}
function buildCard(key){const isDerived=derived.has(key);const c=document.createElement(isDerived?"article":"button");
  if(!isDerived){c.type="button";c.classList.add("interactive");c.addEventListener("click",()=>loadDrill(key,0));c.setAttribute("aria-label","Inspect "+names[key]+" source details");}
  c.classList.add("card");if(["revenue","net_income","cash","gross_margin"].includes(key))c.classList.add("primary");
  const label=document.createElement("span");label.className="label";label.textContent=names[key];c.append(label);
  let raw=valueFor(key,view.current),display=ratios.has(key)?(key==="current_ratio"?(raw===null?"—":Number(raw).toFixed(2)+"×"):percentage(raw)):currency(raw,view.scope.currency);
  const val=document.createElement("strong");val.className="value";val.textContent=display;c.append(val);
  if(Number(raw)<0)c.classList.add("negative");
  const cap=document.createElement("span");cap.className="caption";cap.textContent=cardCaption(key);c.append(cap);
  if(!isDerived){let a=document.createElement("span");a.className="action";a.setAttribute("aria-hidden","true");a.textContent=">";c.append(a);}
  return c;
}
function svgNode(tag,attrs={},txt){const n=document.createElementNS("http://www.w3.org/2000/svg",tag);for(let [k,v] of Object.entries(attrs))n.setAttribute(k,String(v));if(txt!==undefined)n.textContent=txt;return n;}
function chart(container,series,kind,amounts){container.replaceChildren();
  if(amounts&&privacy){let p=document.createElement("p");p.className="chart-message";p.textContent="Amounts hidden. Percentage and ratio views remain available.";container.append(p);return;}
  const points=view.trend;const available=points.flatMap(p=>series.map(k=>valueFor(k,p))).filter(v=>v!==null&&v!==undefined).map(Number);
  if(!available.length){container.textContent="No valid monthly trend is available.";return;}
  const w=650,h=220,left=78,right=16,top=12,bottom=28,pw=w-left-right,ph=h-top-bottom;
  let lo=Math.min(0,...available),hi=Math.max(0,...available);if(lo===hi){lo=-1;hi=1;}const pad=(hi-lo)*.07;hi+=pad;if(lo<0)lo-=pad;
  let y=v=>top+(hi-v)/(hi-lo)*ph,x=i=>left+pw*(i+.5)/points.length;
  const svg=svgNode("svg",{viewBox:"0 0 "+w+" "+h,role:"img","aria-label":series.map(k=>names[k]).join(", ")+" for selected entity and reporting currency"});
  for(let i=0;i<5;i++){let val=lo+(hi-lo)*i/4,py=y(val);svg.append(svgNode("line",{x1:left,x2:w-right,y1:py,y2:py,class:"gridline"}));svg.append(svgNode("text",{x:left-7,y:py+3,"text-anchor":"end",class:"axistext"},amounts?currency(val,view.scope.currency,true):percentage(val)));}
  if(lo<0)svg.append(svgNode("line",{x1:left,x2:w-right,y1:y(0),y2:y(0),class:"zeroline"}));
  points.forEach((p,i)=>{let lab=p.period.slice(5);if(i===0||lab==="01")lab=p.period.slice(2);svg.append(svgNode("text",{x:x(i),y:h-6,"text-anchor":"middle",class:"axistext"},lab));});
  series.forEach((key,j)=>{
    if(kind==="bar"){const bw=Math.max(3,pw/points.length/(series.length+1));points.forEach((p,i)=>{let raw=valueFor(key,p);if(raw===null||raw===undefined)return;let v=Number(raw),cy=y(v),z=y(0);let rect=svgNode("rect",{x:x(i)+(j-(series.length-1)/2)*bw-bw*.42,y:Math.min(cy,z),width:bw*.84,height:Math.max(1,Math.abs(cy-z)),rx:2,fill:colors[key]});rect.append(svgNode("title",{},p.period+" "+names[key]+": "+currency(raw,view.scope.currency)));svg.append(rect);});}
    else {let path="",last=false;points.forEach((p,i)=>{let raw=valueFor(key,p);if(raw===null||raw===undefined){last=false;return;}let xy=x(i)+" "+y(Number(raw));path+=(last?" L ":" M ")+xy;last=true;});svg.append(svgNode("path",{d:path,fill:"none",stroke:colors[key],"stroke-width":2.5,"stroke-linejoin":"round","stroke-linecap":"round"}));points.forEach((p,i)=>{let raw=valueFor(key,p);if(raw===null||raw===undefined)return;let pt=svgNode("circle",{cx:x(i),cy:y(Number(raw)),r:3,fill:colors[key]});pt.append(svgNode("title",{},p.period+" "+names[key]+": "+(amounts?currency(raw,view.scope.currency):percentage(raw))));svg.append(pt);});}
  });container.append(svg);
}
function render(){if(!view)return;$("profit-cards").replaceChildren(...profitCards.map(buildCard));$("liquidity-cards").replaceChildren(...liquidityCards.map(buildCard));
  const fictional=Object.values(view.source_refs).every(ref=>ref.startsWith("SYNTHETIC-"));
  $("source").textContent=fictional?"Fictional demo · export":view.scope.source_kind==="sync"?"Read-only report sync":"Accounting export";
  $("basis").textContent=view.scope.currency+" · "+view.scope.basis;
  $("fresh").textContent=view.scope.loaded_at.replace("T"," ").replace("+00:00","")+" UTC";
  $("detail-status").textContent=view.scope.detail_available?"Mapped export detail":"Report snapshot only";
  chart($("flow-chart"),["revenue","cogs"],"bar",true);chart($("margin-chart"),["gross_margin","net_margin"],"line",false);
  chart($("balance-chart"),["cash","ar","ap"],"line",true);
}
async function refresh(){const id=++activeLoad;activeDrill++;view=null;showError("");
  for(const name of ["profit-cards","liquidity-cards","flow-chart","margin-chart","balance-chart","drill-rows"])$(name).replaceChildren();
  for(const name of ["source","basis","fresh","detail-status"])$(name).textContent="Loading…";
  $("drill-ref").textContent="";$("drill-meta").textContent="";$("drill-subtitle").textContent="Loading selected month…";$("prev").disabled=true;$("next").disabled=true;
  try{let next=await get("/api/dashboard?"+param({entity:$("entity").value,period:$("period").value}));if(id!==activeLoad)return;view=next;render();loadDrill(selectedMetric||"revenue",0);}catch(e){if(id===activeLoad)showError(e.message);}}
function cell(row,text){const td=document.createElement("td");td.textContent=text;row.append(td);}
async function loadDrill(metric,newOffset){if(!view)return;selectedMetric=metric;offset=newOffset;const id=++activeDrill;try{let data=await get("/api/drilldown?"+param({entity:view.scope.entity,period:view.scope.period,metric,offset,limit:20}));if(id!==activeDrill)return;
  $("drill-title").textContent=names[metric]+" · source details";$("drill-subtitle").textContent="Validated reporting metric: "+currency(data.value,data.currency)+" · "+view.scope.entity+" / "+view.scope.period;
  $("drill-ref").textContent=privacy?"Report reference hidden in presentation mode":"Report reference: "+data.source_ref;
  $("drill-rows").replaceChildren(...data.rows.map(r=>{const tr=document.createElement("tr");[r.record_id,r.account_code,r.category,r.record_kind,currency(r.contribution,data.currency),privacy?"Hidden":r.source_ref].forEach(v=>cell(tr,v));return tr;}));
  $("drill-meta").textContent=data.detail_available?(data.total?"Showing "+(offset+1)+"–"+Math.min(offset+data.limit,data.total)+" of "+data.total+" mapped detail records. Contributions use the selected metric's sign.":"No mapped records."):"Report-level provenance only; transaction detail was not supplied.";
  $("prev").disabled=offset===0;$("next").disabled=offset+data.limit>=data.total;
}catch(e){if(id===activeDrill)showError(e.message);}}
$("entity").addEventListener("change",()=>{populatePeriods();refresh();});
$("period").addEventListener("change",refresh);
$("privacy").addEventListener("click",()=>{privacy=!privacy;activeDrill++;$("drill-rows").replaceChildren();$("drill-ref").textContent="";$("drill-subtitle").textContent="Loading selected metric…";$("privacy").setAttribute("aria-pressed",String(privacy));$("privacy").textContent=privacy?"Show amounts":"Hide amounts";render();if(selectedMetric)loadDrill(selectedMetric,offset);});
$("prev").addEventListener("click",()=>loadDrill(selectedMetric,Math.max(0,offset-20)));
$("next").addEventListener("click",()=>loadDrill(selectedMetric,offset+20));
(async()=>{try{scopes=await get("/api/scopes");if(!scopes.length){showError("No complete scopes. Ingest a local snapshot first.");return;}populateEntities();populatePeriods();await refresh();}catch(e){showError(e.message);}})();
