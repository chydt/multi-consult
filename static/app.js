"use strict";
const $=id=>document.getElementById(id);
const names={claude:"Claude",codex:"Codex",gemini:"Gemini"};
const labels={waiting:"等待答复",created:"已登记",reviewing:"评议中",done:"已验收",failed:"运行失败",evaluating:"评分中",awaiting_approval:"待确认",drafting:"拟写中",ready:"待本地验收",blocked:"暂停",disputed:"有异议",analyzed:"分析已核验",interrupted:"已中断"};
const esc=x=>String(x??"").replace(/[<>&"']/g,c=>"&#"+c.charCodeAt(0)+";");
const fmt=(x,d=3)=>x==null||x===""?"未定义":Number(x).toFixed(d);
const cls=x=>x==null?"":x<0?"negative":"positive";
const tag=(s,kind="")=>'<span class="tag '+kind+'">'+esc(s)+'</span>';
const displayTime=x=>new Date(x*1000).toLocaleString("zh-CN",{hour12:false});
let active="",points=[];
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
 return html+'<section><h2>'+(r.pending[0].tag==="proposal"?"独立提案":"匿名交叉评审")+' · 待处理 '+r.pending.length+' 份</h2><p>为每位成员新开会话。复制对应任务，粘贴返回的 JSON 原文。提交后锁定本份答复。</p>'+
 r.pending.map((v,i)=>'<details class="manual" '+(i===0?"open":"")+'><summary>'+esc(names[v.role])+'</summary><textarea readonly rows="6">'+esc(v.prompt)+'</textarea><button data-copy="1">复制任务</button><form data-hash="'+esc(v.hash)+'"><textarea required rows="4" placeholder="在这里粘贴答复"></textarea><button>核对并提交</button></form></details>').join("")+'</section>';
}
function council(data){
  let v=data.council;if(!v)return "";
  let html="<h2>独立提案与交叉评审</h2><div class='grid'>";
  for(let [k,title] of Object.entries(names)){
    let p=v.proposals[k];
    html+='<div class="card"><div class="flex"><b>'+title+'</b>'+tag(v.hold.includes(k)?"待核查":(v.priority===k?"优先小试":v.wins[k]+" 胜"),v.priority===k?"":"muted")+'</div><h3>'+esc(p.title)+'</h3><p>'+esc(p.hypothesis)+'</p><p><b>对照　</b>'+esc(p.baseline)+'</p><p><b>验证　</b>'+esc(p.probe)+'</p><p><b>停止　</b>'+esc(p.stop)+'</p></div>';
  }
  html+='</div><section><details><summary>查看 6 份交叉评分与核验依据</summary>';
  for(let [judge,ballot] of Object.entries(v.reviews))for(let [k,r] of Object.entries(ballot))
    html+='<p><b>'+esc(names[judge])+' → '+esc(names[k])+'　'+fmt(r.total,1)+'</b>　'+esc(r.reason)+'</p><p class="sub">'+esc(r.test)+'</p>';
  return html+"</details></section>";
}
function results(data){
  const m=data.metrics;
  if(!m)return "";
  const stat=(a,b,t,color="")=>'<section><span>'+a+'</span><strong class="'+color+'">'+b+'</strong><small>'+t+'</small></section>';
  let html='<div class="stats">'+stat("平均增益",fmt(m.delta_db),"逐景差值 · dB",cls(m.delta_db))+
    stat("改善场景",m.improved+" / "+m.scenes,"受损 "+m.damaged+" · 持平 "+m.tied+" · 未定义 "+m.undefined)+
    stat("细节误差比",fmt(m.detail_ratio),"小于 1 表示误差下降")+stat("光度匹配后",fmt(m.matched_delta_db),"仅作离线解释 · dB")+'</div>';
  html+='<section><div class="flex"><h2>逐景峰值信噪比变化</h2><div class="key"><span class="positive">提升</span><span class="negative">下降</span></div></div><canvas id="chart" role="img" aria-label="各场景的峰值信噪比差，单位分贝"></canvas><p class="sub">横轴按样本编号排序 · 基线 '+fmt(m.base_db)+' dB　候选 '+fmt(m.candidate_db)+' dB　结构与细节误差下降 '+m.detail_improved+' 景</p></section>';
  const route={frequency:"优先检查频带恢复",photometry:"优先检查光度变化",undecided:"证据不足，保留不同解释"};
  html+='<div class="note">筛查建议　'+esc(route[m.route])+'。'+(data.kind==="demo"?"仅用于验证程序流程。":"该提示不能代替正式统计检验。")+'</div>';
  return html+'<section><div class="flex"><h2>逐景数据</h2><a href="/csv/'+data.id+'" download="scenes.csv">下载 CSV</a></div><div class="scroll"><table><thead><tr><th>样本编号</th><th>基线 dB</th><th>候选 dB</th><th>差值 dB</th><th>匹配后差值</th></tr></thead><tbody>'+
    data.rows.map(r=>'<tr><td>'+esc(r.sample_id)+'</td><td>'+fmt(r.base)+'</td><td>'+fmt(r.candidate)+'</td><td class="'+cls(r.delta)+'">'+fmt(r.delta)+'</td><td>'+fmt(r.delta_matched)+'</td></tr>').join("")+'</tbody></table></div></section>';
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
    points=r.rows||[];
    const demo=r.kind==="demo";
    $("workspace").innerHTML='<div class="top"><div><div class="eyebrow">运行记录　'+r.id+'</div><h1>'+({demo:"合成图像恢复实验",paired:"开发集配对评价",council:"三方方案评议"})[r.kind]+'</h1><small>'+esc(displayTime(r.created))+(demo?'　随机种子 '+r.seed+'　正则系数 '+Number(r.regularizer.toPrecision(4)):'　模型请求 '+r.calls+' 次')+'</small></div>'+tag(labels[r.status])+'</div>'+
      (demo?'<div class="note">离线演示　评议使用预置样例，合成图像的反卷积与误差由本机实际计算。</div>':'')+
      manual(r)+results(r)+council(r)+'<section class="trail"><h2>执行记录</h2>'+r.events.map(x=>'<div><time>'+esc(displayTime(x.at))+'</time>　'+esc(x.detail)+'</div>').join("")+'</section>';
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
$("briefForm").onsubmit=e=>localSubmit(e,"/api/plan",{brief:$("brief").value});
$("workspace").onsubmit=e=>localSubmit(e,"/api/reply",{id:active,hash:e.target.dataset.hash,text:e.target.querySelector("textarea").value});
$("workspace").onclick=async e=>{
 if(e.target.dataset.copy){
  const area=e.target.previousElementSibling;area.select();
  try{await navigator.clipboard.writeText(area.value);e.target.textContent="已复制"}
  catch{e.target.textContent="已选中，请手动复制"}
 }
};
window.addEventListener("resize",chart);load();
