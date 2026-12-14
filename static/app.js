"use strict";
const $=id=>document.getElementById(id);
const names={claude:"Claude",codex:"Codex",gemini:"Gemini"};
const labels={frozen:"已冻结",waiting:"等待答复",created:"已登记",reviewing:"评议中",done:"已验收",failed:"运行失败",evaluating:"评分中",awaiting_approval:"待确认",drafting:"拟写中",ready:"待本地验收",blocked:"暂停",disputed:"有异议",analyzed:"分析已核验",interrupted:"已中断"};
const esc=x=>String(x??"").replace(/[<>&"']/g,c=>"&#"+c.charCodeAt(0)+";");
const fmt=(x,d=3)=>x==null||x===""?"未定义":Number(x).toFixed(d);
const cls=x=>x==null?"":x<0?"negative":"positive";
const tag=(s,kind="")=>'<span class="tag '+kind+'">'+esc(s)+'</span>';
const displayTime=x=>new Date(x*1000).toLocaleString("zh-CN",{hour12:false});
let active="",points=[],current=null;
async function request(url,options){
  const res=await fetch(url,options), data=await res.json();
  if(!res.ok) throw Error(data.error||"请求失败");
  return data;
}
function chart(){
  const canvas=$("chart");
  if(!canvas||!points.length)return;
  const w=canvas.clientWidth,h=200,ctx=canvas.getContext("2d"),d=window.devicePixelRatio||1;
  canvas.width=w*d;canvas.height=h*d;ctx.scale(d,d);
  const values=points.map(p=>p.delta===""?null:Number(p.delta));
  const top=Math.max(.2,...values),bottom=Math.min(0,...values);
  const pos=v=>12+(top-v)*155/(top-bottom);
  const step=(w-59)/values.length;
  ctx.font="11px Segoe UI, sans-serif";
  for(let n=0;n<=4;n++){
    const v=bottom+(top-bottom)*n/4;
    ctx.fillStyle="#677c88";ctx.textAlign="right";ctx.fillText(fmt(v,2),37,pos(v)+3);
    ctx.fillStyle="#e7edf0";ctx.fillRect(43,pos(v),w-48,1);
  }
  ctx.fillStyle="#9fb2ba";ctx.fillRect(43,pos(0),w-48,1);
  values.forEach((v,i)=>{
    const x=51+step*(i+.5),width=Math.min(34,step*.64);
    if(v!=null){ctx.fillStyle=v<0?"#c26742":"#098472";ctx.fillRect(x-width/2,Math.min(pos(v),pos(0)),width,Math.abs(pos(v)-pos(0)))}
    if(i%Math.max(1,Math.ceil(36/step))===0){ctx.fillStyle="#657b86";ctx.textAlign="center";ctx.fillText(i+1,x,186)}
  });
}
function manual(r){
 if(r.mode!=="manual")return "";
 let html='<div class="note">手动评议 · 回答来自人工导入，平台无法验证提交方的模型身份。</div>';
 if(!r.pending?.length)return html;
 return html+'<section><h2>'+(({proposal:"独立提案",review:"匿名交叉评审",reverse:"换序复评",reply:"原案澄清",confirm:"阻断复核"})[r.pending[0].tag])+' · 待处理 '+r.pending.length+' 份</h2><p>为每位成员新开会话。复制对应任务，粘贴返回的 JSON 原文。提交后锁定本份答复。</p>'+
 r.pending.map((v,i)=>'<details class="manual" '+(i===0?"open":"")+'><summary>'+esc(names[v.role])+'</summary><textarea readonly rows="6">'+esc(v.prompt)+'</textarea><button data-copy="1">复制任务</button><form data-hash="'+esc(v.hash)+'"><textarea required rows="4" placeholder="在这里粘贴答复"></textarea><button>核对并提交</button></form></details>').join("")+'</section>';
}
function scopeView(data){
  const s=data.scope;
  if(!s)return "";
  return '<section class="scope"><div class="flex"><h2>'+esc(s.anchor)+'</h2>'+tag(data.registration?"预注册已冻结":"主比较已锁定")+'</div>'+
    (data.question?'<p>'+esc(data.question)+'</p>':"")+
    '<p class="rule"><b>'+esc(s.candidate)+' − '+esc(s.control)+'</b>　'+s.scenes+' 景 · 增益区间下界至少 '+s.min_gain_db+' dB · 下降超过 '+s.damage_db+' dB 的场景不超过 '+s.max_damaged+' 景</p>'+
    '<p class="sub">辅助组　'+esc(s.other_arms.join("、")||"无")+'　　GPU 上限 '+s.gpu_hours+' 小时　　附加核查至多 '+s.max_checks+' 项</p></section>';
}
function evidence(label,obj){
  let html='<details><summary>'+label+'</summary>';
  for(const [judge,ballot] of Object.entries(obj))for(const [k,r] of Object.entries(ballot)){
    html+='<p><b>'+esc(names[judge])+' → '+esc(names[k])+'　'+fmt(r.total,1)+'</b>　'+esc(r.reason)+'</p><p class="sub">'+esc(r.test)+'</p>';
    if(r.hold)html+='<p class="negative">原始阻断 · '+esc(r.hold_type)+'　'+esc(r.field)+'　'+esc(r.quote)+'</p>';
    if(r.deletions?.length)html+='<p>可删减　'+esc(r.deletions[0])+'</p>';
  }
  return html+"</details>";
}
function freezeView(data,role){
  const v=data.council,r=data.registration,p=v.proposals[role];
  if(!p)return "";
  const integ=v.integration[role],needs=role!==v.priority||v.order_conflicts.length>0;
  const lines=integ.must_do.map(t=>esc(t.test)).join(" ")||"无附加核查";
  const parked=[...new Set(integ.corrections.filter(t=>t.disposition==="defer").map(t=>t.item))];
  const challenges=Object.entries(v.proposals).filter(([k])=>k!==role).map(([,x])=>
    '<p>'+esc(x.rival)+' · '+esc(x.falsifier)+'</p>').join("");
  return '<section class="scope"><h2>'+(r?"已冻结":"冻结前确认")+' · '+esc(p.title)+'</h2>'+
    '<p><b>唯一主案　</b>'+esc(p.hypothesis)+'</p><p><b>停止条件　</b>'+esc(p.stop)+'</p>'+
    '<p class="rule"><b>必查　</b>'+lines+'</p>'+
    '<details><summary>保留的竞争解释与反例 · 不新增实验</summary>'+challenges+'</details>'+
    '<details><summary>暂缓建议 · '+parked.length+' 项</summary>'+parked.map(x=>'<p>'+esc(x)+'</p>').join("")+'</details>'+
    (r?'<p class="sub">理由　'+esc(r.reason||"采用稳定优先项")+'　·　关联评价时使用 --plan '+esc(data.id)+(integ.must_do.length?"，必查通过后用 --check-note 填写依据":"")+'</p>':
    '<form data-choice="'+esc(role)+'"><label>核验依据'+(needs?"（必填）":"（选填）")+'<textarea rows="2" maxlength="800" '+(needs?"required":"")+'></textarea></label>'+
    '<label class="check"><input type="checkbox" required>确认上述范围及反例，冻结后变更须另开任务</label><button class="accent">冻结预注册</button></form>')+'</section>';
}
function council(data){
  const v=data.council;
  if(!v)return "";
  let html="<h2>独立提案与交叉评审</h2>";
  if(v.order_conflicts?.length)html+='<div class="note">正反顺序下判断不一致，相关票按平局处理。评委　'+esc(v.order_conflicts.map(k=>names[k]).join("、"))+'</div>';
  if(v.shared_fields?.length)html+='<div class="note">三案出现相同假设或检验，请独立核实。已取消自动推荐。</div>';
  if(v.hold.length)html+='<div class="note">未解决阻断的方案不可冻结。可选择未阻断方案，或修订任务后重新评议。</div>';
  html+='<div class="grid">';
  for(let [k,title] of Object.entries(names)){
    let p=v.proposals[k];
    html+='<div class="card"><div class="flex"><b>'+title+'</b>'+tag(v.hold.includes(k)?"待核查":(v.priority===k?"优先小试":v.wins[k]+" 胜"),v.priority===k?"":"muted")+'</div><h3>'+esc(p.title)+'</h3><p>'+esc(p.hypothesis)+'</p><p><b>对照　</b>'+esc(p.baseline)+'</p><p><b>验证　</b>'+esc(p.probe)+'</p><p><b>停止　</b>'+esc(p.stop)+'</p>';
    if(v.integration){
      html+='<p><b>依赖　</b>'+esc(p.assumption)+'</p><p><b>竞争解释　</b>'+esc(p.rival)+'</p><p><b>反例　</b>'+esc(p.falsifier)+'</p><p class="sub">预期 '+fmt(p.prediction,2)+' dB · GPU '+esc(p.cost)+' 小时</p>';
      if(data.mode==="manual"&&!data.registration&&!v.hold.includes(k))
        html+='<button data-pick="'+k+'">预览本案</button>';
    }
    html+='</div>';
  }
  html+='</div><section>'+evidence(v.reverse?"首轮评审 · 6 项评分":"查看 6 份交叉评分与核验依据",v.reviews);
  if(v.reverse)html+=evidence("交换顺序复评 · 6 项评分",v.reverse);
  if(v.rebuttal?.state==="complete"){
    html+='<details><summary>澄清与原评委复核</summary>';
    for(const [k,t] of Object.entries(v.rebuttal.replies))if(t)html+='<p>'+esc(names[k])+'　'+esc(t.clarification)+'</p>';
    for(const [j,ballot] of Object.entries(v.rebuttal.confirmations))for(const [k,t] of Object.entries(ballot))
      html+='<p>'+esc(names[j])+' → '+esc(names[k])+'　'+(t.verdict==="resolved"?"已排除":"仍成立")+'　'+esc(t.evidence)+'</p>';
    html+='</details>';
  }
  html+='</section>';
  if(v.integration&&(data.mode==="manual"||data.registration)){
    const role=data.registration?.choice||v.priority;
    html+='<div id="freezePane">'+(role?freezeView(data,role):"")+'</div>';
  }
  return html;
}
function summary(m){
  if(!m.arms)return "";
  const ci=s=>s.ci95_db?s.ci95_db.map(x=>fmt(x)).join(" 至 "):"未定";
  let html=m.decision?'<div class="note"><b>开发集主比较 · '+esc(m.decision.verdict)+'</b>　'+esc(m.decision.reason)+'。超过受损容差 '+m.damaged_over_margin+' 景。本轮已结束。</div>':"";
  if(m.forecast)html+='<section class="scope"><h2>对照原案预期</h2><p>预期 '+fmt(m.forecast.expected_db)+' dB　实测 '+fmt(m.forecast.observed_db)+' dB　偏差 '+fmt(m.forecast.error_db)+' dB</p><p class="sub">判定只针对预先设定的性能门槛，不能据此确认机制。</p></section>';
  html+='<section><h2>逐景配对比较 · 对照为 '+esc(m.control)+'</h2><div class="scroll"><table><thead><tr><th>组名</th><th>平均增益 dB</th><th>95% 区间 dB</th><th>结构相似性变化</th><th>改善 / 受损</th></tr></thead><tbody>';
  for(const [name,t] of Object.entries(m.arms)){
    html+='<tr><td>'+esc(name)+(name===m.primary?" · 主比较":"")+'</td><td>'+fmt(t.delta_db)+'</td><td>'+ci(t)+'</td><td>'+fmt(t.delta_ssim,4)+'</td><td>'+t.improved+' / '+t.damaged+'</td></tr>';
  }
  html+='</tbody></table></div>';
  for(const [name,t] of Object.entries(m.primary_vs_other||{}))
    html+='<p>辅助诊断　'+esc(m.primary)+' − '+esc(name)+'　'+fmt(t.delta_db)+' dB，区间 '+ci(t)+'</p>';
  return html+'<p class="sub">按场景配对重采样 10,000 次。下方图表展示主比较，下载表包含所有组。区间仅供开发集筛查。</p></section>';
}
function results(data){
  const m=data.metrics;
  if(!m)return "";
  const stat=(a,b,t,color="")=>'<section><span>'+a+'</span><strong class="'+color+'">'+b+'</strong><small>'+t+'</small></section>';
  let html=summary(m)+'<div class="stats">'+stat("平均增益",fmt(m.delta_db),"逐景差值 · dB",cls(m.delta_db))+
    stat("改善场景",m.improved+" / "+m.scenes,"受损 "+m.damaged+" · 持平 "+m.tied+" · 未定义 "+m.undefined)+
    stat("细节误差比",fmt(m.detail_ratio),"小于 1 表示误差下降")+stat("光度匹配后",fmt(m.matched_delta_db),"仅作离线解释 · dB")+'</div>';
  html+='<section><div class="flex"><h2>逐景峰值信噪比变化</h2><div class="key"><span class="positive">提升</span><span class="negative">下降</span></div></div><canvas id="chart" role="img" aria-label="各场景的峰值信噪比差，单位分贝"></canvas><p class="sub">横轴按样本编号排序 · 基线 '+fmt(m.base_db)+' dB　候选 '+fmt(m.candidate_db)+' dB　结构与细节误差下降 '+m.detail_improved+' 景</p></section>';
  const route={frequency:"优先检查频带恢复",photometry:"优先检查光度变化",undecided:"证据不足，保留不同解释"};
  html+='<div class="note">筛查建议　'+esc(route[m.route])+'。'+(data.kind==="demo"?"仅用于验证程序流程。":"该提示不能代替正式统计检验。")+'</div>';
  return html+'<section><div class="flex"><h2>逐景数据</h2><a href="/csv/'+data.id+'" download="scenes.csv">下载 CSV</a></div><div class="scroll"><table><thead><tr><th>样本编号</th><th>基线 dB</th><th>候选 dB</th><th>差值 dB</th><th>匹配后差值</th></tr></thead><tbody>'+
    points.map(r=>'<tr><td>'+esc(r.sample_id)+'</td><td>'+fmt(r.base)+'</td><td>'+fmt(r.candidate)+'</td><td class="'+cls(r.delta)+'">'+fmt(r.delta)+'</td><td>'+fmt(r.delta_matched)+'</td></tr>').join("")+'</tbody></table></div></section>';
}
async function load(key){
  $("error").textContent="";
  try{
    const {system,runs}=await request("/api/status");
    $("ready").textContent="本地服务在线 · Python "+system.python;
    $("models").innerHTML=Object.entries(names).map(([k,t])=>'<div class="flex">'+t+tag(system.api[k]?"接口已配置":system.peer["peer-consult"]&&system.peer[k==="gemini"?"agy":k]?"检测到命令行":"未配置","muted")+'</div>').join("");
    active=key||active||runs[0]?.id;
    $("runs").innerHTML=runs.map(r=>'<button class="'+(r.id===active?"on":"")+'" data-id="'+r.id+'">'+esc(labels[r.status])+' · '+r.id.slice(0,8)+'<small>'+esc(displayTime(r.updated))+'</small></button>').join("");
    if(!active)return;
    const r=await request("/api/run/"+active);
    if(r.id!==active)return;
    current=r;points=(r.rows||[]).filter(x=>!x.arm||x.arm===r.metrics.primary);
    const demo=r.kind==="demo";
    $("workspace").innerHTML='<div class="top"><div><div class="eyebrow">运行记录　'+r.id+'</div><h1>'+({demo:"合成图像恢复实验",paired:"开发集配对评价",council:"三方方案评议"})[r.kind]+'</h1><small>'+esc(displayTime(r.created))+(demo?'　随机种子 '+r.seed+'　正则系数 '+Number(r.regularizer.toPrecision(4)):'　模型请求 '+r.calls+' 次')+'</small></div>'+tag(labels[r.status])+'</div>'+
      (demo?'<div class="note">离线演示　评议使用预置样例，合成图像的反卷积与误差由本机实际计算。</div>':'')+
      scopeView(r)+manual(r)+results(r)+council(r)+'<section class="trail"><details><summary>执行记录 · '+r.events.length+' 条</summary>'+r.events.map(x=>'<div><time>'+esc(displayTime(x.at))+'</time>　'+esc(x.detail)+'</div>').join("")+'</details></section>';
    chart();
  }catch(e){$("error").textContent=e.message}
}
$("runs").onclick=e=>{const b=e.target.closest("button");if(b)load(b.dataset.id)};
$("refresh").onclick=()=>load();
$("demo").onsubmit=async e=>{
 e.preventDefault();$("start").disabled=true;$("start").textContent="验证中…";
 try{const fd=new FormData(e.target);const res=await request("/api/demo",{method:"POST",headers:{"Content-Type":"application/json","X-Multi-Consult":"local"},body:JSON.stringify({seed:Number(fd.get("seed")),k:Number(fd.get("k"))})});await load(res.id)}
 catch(err){$("error").textContent=err.message}
 finally{$("start").disabled=false;$("start").textContent="运行离线验证"}
};
$("new").onclick=()=>{$("briefPanel").hidden=false;$("brief").focus()};
$("cancel").onclick=()=>{$("briefPanel").hidden=true};
async function localSubmit(e,url,body){
 e.preventDefault();
 const b=e.target.querySelector("button");b.disabled=true;
 try{
  const answer=await request(url,{method:"POST",headers:{"Content-Type":"application/json","X-Multi-Consult":"local"},body:JSON.stringify(body)});
  $("briefPanel").hidden=true;await load(answer.id);
 }catch(err){$("error").textContent=err.message;$("error").scrollIntoView({block:"center"})}
 finally{b.disabled=false}
}
$("strict").onchange=()=>{
 const strict=$("strict").checked;
 $("scope").hidden=$("scope").disabled=!strict;
 $("workload").textContent=strict?"3 份独立提案和 6 份双序评审。每次请开新会话，平台不会自动外发。":"简评只交换 6 份答复，不锁预算、不复评、不作预注册判定。";
};
$("briefForm").onsubmit=e=>{
 const f=new FormData(e.target), body={brief:$("brief").value};
 if($("strict").checked){
  body.scope={anchor:f.get("anchor"),control:f.get("control"),candidate:f.get("candidate"),
    other_arms:f.get("other_arms").split(",").map(x=>x.trim()).filter(Boolean),rebuttal:f.has("rebuttal")};
  for(const k of ["scenes","min_gain_db","damage_db","max_damaged","gpu_hours","max_checks"])body.scope[k]=Number(f.get(k));
 }
 return localSubmit(e,"/api/plan",body);
};
$("workspace").onsubmit=e=>{
 const form=e.target, txt=form.querySelector("textarea").value;
 if(form.dataset.choice)return localSubmit(e,"/api/freeze",{id:current.id,choice:form.dataset.choice,reason:txt,approve:form.querySelector("input").checked});
 return localSubmit(e,"/api/reply",{id:current.id,hash:form.dataset.hash,text:txt});
};
$("workspace").onclick=async e=>{
 if(e.target.dataset.pick){
  $("freezePane").innerHTML=freezeView(current,e.target.dataset.pick);
  $("freezePane").scrollIntoView({block:"center"});
 }
 if(e.target.dataset.copy){
  const area=e.target.previousElementSibling;area.select();
  try{await navigator.clipboard.writeText(area.value);e.target.textContent="已复制"}
  catch{e.target.textContent="已选中，请手动复制"}
 }
};
window.addEventListener("resize",chart);load();
