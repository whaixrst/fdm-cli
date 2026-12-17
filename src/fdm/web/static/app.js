"use strict";

const STAGE_META = {
  generate:      {name:"模型生成",     group:"01 · MODEL GENERATION", brief:"参考图片 / ComfyUI / source.glb",description:"查看 ComfyUI 生成模型或人工导入的 GLB；参考素材在独立面板管理。"},
  source:        {name:"源 3MF",      group:"01 · RECOLOR",brief:"人工导入原始 Bambu 工程",description:"在 Bambu Studio 确认单网格与实际耗材槽后导入原始工程。"},
  "color-plan":  {name:"上色方案",     group:"01 · RECOLOR",brief:"配准 / 颜色到耗材槽 / 未决面",description:"以冻结视图的路径填写 color-plan.json，人工核对配准、耗材映射及未决面策略。"},
  recolor:       {name:"面级上色",     group:"01 · RECOLOR",brief:"保留原始几何",description:"按人工审核过的方案上色；无法确定的面不能自动猜色。"},
  analyze:       {name:"几何分析",     group:"02 · DFAM ENGINE",      brief:"Blender · 网格检测",description:"检查模型拓扑、连通组件、非流形边和制造风险。"},
  plan:          {name:"制造方案",     group:"02 · DFAM ENGINE",      brief:"算子适用性与阻断原因",description:"根据分析与制造策略判断是否可以安全自动修改。"},
  manufacture:   {name:"制造处理",     group:"02 · DFAM ENGINE",      brief:"Blender · 几何修改",description:"执行受支持、经过约束检查的几何操作。"},
  verify:        {name:"改造复检",     group:"02 · DFAM ENGINE",      brief:"模型重新扫描与验证",description:"比较制造前后模型并检查几何结果。"},
  parts:         {name:"零件与耗材",   group:"02 · DFAM ENGINE",      brief:"Parts GLB / 材质映射",description:"导出独立零件，记录材质与实际耗材的映射。"},
  package:       {name:"Bambu 工程",  group:"03 · SLICING & VALIDATION",brief:"人工生成 model.3mf",description:"当前需要在 Bambu Studio 中人工创建及检查项目文件。"},
  slice:         {name:"切片",         group:"03 · SLICING & VALIDATION",brief:"Bambu Studio · 刀路",description:"调用切片引擎生成 sliced.3mf。"},
  "slice-audit": {name:"切片审计",     group:"03 · SLICING & VALIDATION",brief:"G-code / 层与挤出统计",description:"检查当前 3MF 的真实刀路和逐盘基础挤出证据。"},
  review:        {name:"人工验收",     group:"03 · SLICING & VALIDATION",brief:"外观 / 颜色 / 支撑",description:"人工复核 Bambu 预览、材料与支撑，不自动批准。"}
};
const STATUS_META = {
  pending:["未开始","pending"],
  running:["运行中","alert"],
  awaiting_review:["待人工确认","alert"],
  approved:["已审核","done"],
  done:["已完成","done"],
  failed:["失败","failed"],
  skipped:["已跳过","done"]
};
const SIDES = {front:"正面",left:"左侧",back:"背面",right:"右侧",top:"顶面",bottom:"底面"};
const state = {token:null,projects:[],project:null,session:null,refs:null,runRefs:null,
               selectedStage:null,busy:false,refreshing:false,refreshNumber:0,refreshSequence:0};
const $ = selector => document.querySelector(selector);

function node(tag, className="", text=""){
  const n=document.createElement(tag);
  if(className)n.className=className;
  if(text!==null)n.textContent=String(text);
  return n;
}
function add(parent,...children){children.forEach(x=>parent.append(x));return parent;}
function clear(parent){parent.replaceChildren();return parent;}
function params(obj){return new URLSearchParams(obj).toString();}
function short(s,n=34){return s&&String(s).length>n?String(s).slice(0,n-1)+"…":(s||"");}
function size(bytes){
  if(!Number.isInteger(bytes))return "—";
  if(bytes<1024)return bytes+" B";
  if(bytes<1048576)return (bytes/1024).toFixed(1)+" KiB";
  return (bytes/1048576).toFixed(1)+" MiB";
}
function toast(message,isError=false){
  const area=$("#toast");
  area.textContent=message;
  area.classList.toggle("error",isError);
  area.classList.remove("is-hidden");
  clearTimeout(toast.timer);
  toast.timer=setTimeout(()=>area.classList.add("is-hidden"),4700);
}
async function api(url,options={}){
  const headers=new Headers(options.headers||{});
  if(options.method==="POST")headers.set("X-FDM-Token",state.token||"");
  const response=await fetch(url,{...options,headers,cache:"no-store"});
  if(!response.ok){
    let reason="HTTP "+response.status;
    try{reason=(await response.json()).error||reason;}catch(_){}
    throw Object.assign(new Error(reason),{status:response.status});
  }
  return response.json();
}
function meta(stage){return STAGE_META[stage]||{name:stage,group:"OTHER STAGES",brief:"Pipeline stage",description:"按项目 Pipeline 配置执行。"};}
function statusView(row,progress){
  if(row.id==="plan"&&progress.plan?.decision==="manual_required"&&
     row.id===progress.current_stage)return ["需要人工处理","alert"];
  return STATUS_META[row.status]||[row.status,"pending"];
}

async function init(){
  try{
    const bootstrap=await api("/api/bootstrap");
    state.token=bootstrap.token;
    $("#workspacePath").textContent=bootstrap.workspace;
    await refreshProjects();
    if(state.projects.length)await selectProject(state.projects[0].id);
    else{$("#emptyState").querySelector("p").textContent="当前工作空间还没有 Project。可先使用 fdm new 创建模型项目。";}
    $("#lastUpdated").textContent="已连接";
  }catch(err){toast("连接失败："+err.message,true);$("#lastUpdated").textContent="连接失败";}
}
async function refreshProjects(){
  const result=await api("/api/projects");
  state.projects=result.projects;
  renderProjects();
}
function renderProjects(){
  const container=clear($("#projects"));
  $("#projectCount").textContent=String(state.projects.length);
  if(!state.projects.length)return add(container,node("div","sidebar-placeholder","暂无项目"));
  for(const project of state.projects){
    const btn=node("button","project-button"+(state.project===project.id?" selected":""));
    btn.type="button";
    const avatar=node("span","project-avatar",(project.title||project.id).slice(0,1).toUpperCase());
    const label=node("div","project-label");
    add(label,node("strong","",project.title||project.id),node("small","",project.id));
    add(btn,avatar,label);
    btn.onclick=()=>selectProject(project.id).catch(e=>toast(e.message,true));
    container.append(btn);
  }
}
async function selectProject(projectId){
  if(state.busy)return;
  state.project=projectId;
  state.selectedStage=null;
  renderProjects();
  await refreshSession();
}
async function refreshSession(){
  if(!state.project)return;
  const current=state.project;
  const refresh=++state.refreshSequence;
  const response=await api("/api/session?"+params({project:current}));
  if(current!==state.project||refresh!==state.refreshSequence)return;
  state.session=response.session;
  state.refs=response.references;
  state.runRefs=response.run_references;
  if(!state.selectedStage ||
      !state.session.progress.stages.some(s=>s.id===state.selectedStage)){
    state.selectedStage=state.session.progress.current_stage ||
      state.session.progress.stages[0]?.id||null;
  }
  renderDashboard();
  await refreshLogs(refresh);
  if(refresh!==state.refreshSequence)return;
  $("#lastUpdated").textContent="更新于 "+new Date().toLocaleTimeString("zh-CN",{hour12:false});
}
function renderDashboard(){
  $("#emptyState").classList.add("is-hidden");
  $("#dashboard").classList.remove("is-hidden");
  const project=state.projects.find(p=>p.id===state.project);
  const data=state.session,progress=data.progress;
  $("#projectTitle").textContent=project?.title||state.project;
  $("#projectSubtitle").textContent=state.project+"  ·  "+(project?.route||"reconstruction")+"  ·  "+data.run_count+" 次运行";
  $("#projectBreadcrumb").textContent=state.project;
  const warnings=data.warnings||[];
  $("#sessionWarnings").textContent=warnings.join(" · ");
  $("#sessionWarnings").classList.toggle("is-hidden",!warnings.length);
  $("#progressText").textContent=progress.completed+" / "+progress.total;
  $("#currentStageName").textContent=progress.current_stage?meta(progress.current_stage).name:"—";
  $("#runStatus").textContent=({created:"未开始",not_started:"未开始",running:"执行中",blocked:"已暂停",completed:"已完成",failed:"执行失败",paused:"已暂停",unavailable:"无法读取"})[progress.status]||progress.status;
  $("#nextAction").textContent=actionLabel(data.next?.action);
  $("#nextAction").title=data.next?.reason||"";
  $("#stageCounter").textContent=progress.total+" STAGES";
  renderRunSelector(data);
  renderProgress(progress);
  renderStages(progress);
  renderDetails(progress);
  renderReferences();
}
function actionLabel(action){
  const labels={create_run:"新建 Run",execute_pending_stage:"继续执行",human_import_and_approve:"等待人工导入",
    manual_manufacturing_required:"人工处理模型",inspect_invalid_evidence:"检查产物证据",
    validate_run:"待 CLI 校验",release_reviewed_run:"发布前复核",inspect_failed_stage:"排查失败",
    recover_stage_commit:"恢复阶段提交",
    inspect_ambiguous_submission:"检查 ComfyUI 队列",inspect_or_resume_existing:"检查执行或恢复"};
  return labels[action]||short(action||"查看建议",20);
}
function renderRunSelector(data){
  const select=clear($("#runSelect"));
  if(!data.runs.length){
    const opt=new Option("尚未创建 Run","");select.append(opt);select.disabled=true;
  }else{
    select.disabled=false;
    for(const r of data.runs)select.add(new Option(r.id,r.id));
    select.value=data.active_run||"";
  }
}
function renderProgress(progress){
  const container=clear($("#progressRail"));
  progress.stages.forEach(row=>{
    const bar=node("span");
    if(["done","approved","skipped"].includes(row.status))bar.classList.add("complete");
    if(row.id===progress.current_stage)bar.classList.add("current");
    if(row.status==="failed")bar.classList.add("failed");
    bar.title=meta(row.id).name+" · "+statusView(row,progress)[0];
    container.append(bar);
  });
}
function renderStages(progress){
  const list=clear($("#stageList"));
  let group=null;
  for(const item of progress.stages){
    const info=meta(item.id);
    if(info.group!==group){
      group=info.group;
      list.append(node("div","stage-group-name",group));
    }
    const [status,kind]=statusView(item,progress);
    const className="stage-item"+(state.selectedStage===item.id?" selected":"")+
       (kind==="done"?" complete":kind==="alert"?" alert":kind==="failed"?" failed":"");
    const btn=node("button",className);btn.type="button";
    const number=node("span","stage-number",String(item.number).padStart(2,"0"));
    const summary=node("span","stage-info");
    add(summary,node("strong","",info.name),node("small","",info.brief));
    const badge=node("span","status-text "+kind,status);
    add(btn,number,summary,badge);
    btn.onclick=()=>{state.selectedStage=item.id;renderStages(progress);renderDetails(progress);};
    list.append(btn);
  }
}
function renderDetails(progress){
  const row=progress.stages.find(x=>x.id===state.selectedStage);
  const container=clear($("#stageDetails"));
  if(!row)return add(container,node("p","muted","请先创建 Run。"));
  const info=meta(row.id),[status,kind]=statusView(row,progress);
  const head=node("div","details-head");
  const text=node("div");
  add(text,node("p","eyebrow","STAGE "+String(row.number).padStart(2,"0")+" / "+progress.total),
       node("h3","",info.name),node("p","",info.description));
  add(head,text,node("span","tag "+kind,status));
  container.append(head);

  if(row.status==="failed"&&row.error)container.append(node("div","hint error",row.error));
  if(row.status==="awaiting_review"){
    container.append(node("div","hint warning","此阶段等待人工处理。网页不会自动导入、批准或绕过 CLI 的审核门禁。"));
  }
  if(row.id==="analyze"&&progress.analysis)renderAnalysis(container,progress.analysis);
  if(row.id==="plan"&&progress.plan)renderPlan(container,progress.plan);
  if(row.id==="slice-audit")container.append(node("div","hint","刀路审计属于结构与挤出证据检查，不等于实物打印已通过。"));
  const divider=node("div","divider");container.append(divider);
  container.append(node("div","subheading","阶段产物"));
  if(!row.artifacts.length)container.append(node("p","muted","该阶段尚未生成已登记的产物。"));
  for(const artifact of row.artifacts)renderArtifact(container,artifact);
  if(!state.session.active_run){
    container.append(node("div","hint","尚无 Run。上传参考图片后，点击顶部「新建 Run」可将输入固定为本次执行快照。"));
  }
}
function referenceGrid(items,run){
  const grid=node("div","view-grid");
  for(const record of items){
    const basename=record.path.split("/").pop();
    const label=SIDES[basename.replace(/\.png$/i,"")]||record.bindings?.[0]||basename;
    const card=node("div","view-card");
    const preview=node("div","view-image");
    if(record.exists&&!record.invalid){
      const image=node("img");image.alt=label;
      image.loading="lazy";
      image.src="/api/reference?"+params({project:state.project,path:record.path,v:record.revision||"",...(run?{run}:{})});
      image.onerror=()=>preview.replaceChildren(node("span","muted","预览不可用"));
      preview.append(image);
    }else preview.append(node("span","view-placeholder","▧"));
    const foot=node("div","view-footer");
    add(foot,node("strong","",label+(record.required?" · 必填":"")),node("small","",record.path),
        node("small","",record.invalid?"文件不可用："+record.invalid:!record.exists?"尚未上传":
          (record.width?record.width+" × "+record.height+" · ":"")+size(record.bytes)));
    if(!run&&record.path.toLowerCase().endsWith(".png")){
      const labelEl=node("label","view-upload",record.exists?"替换图片":"选择 PNG");
      const input=node("input");input.type="file";input.accept="image/png";
      input.setAttribute("aria-label","上传"+label);
      input.addEventListener("change",async()=>{
        const file=input.files?.[0];if(!file||state.busy)return;
        if(record.exists&&!window.confirm("替换 "+label+"？旧图将归档，已创建的 Run 不会改变。"))return;
        await upload(record.path,file);
      });
      labelEl.append(input);foot.append(labelEl);
    }
    add(card,preview,foot);grid.append(card);
  }
  return grid;
}
function renderReferences(){
  const container=$("#referenceDetails");
  const signature=JSON.stringify([state.project,state.refs,state.runRefs]);
  if(container.dataset.signature===signature)return; // Do not re-download images on every poll.
  const saved=Object.fromEntries([...container.querySelectorAll("details")].map(x=>[x.dataset.scope,x.open]));
  clear(container);container.dataset.signature=signature;
  const current=state.runRefs;
  if(current){
    const section=node("details");section.dataset.scope="run";section.open=saved.run??true;
    add(section,node("summary","","当前 Run 的冻结参考图（只读）"),
        node("p","muted",current.run_id+" · 预览时核对文件 SHA-256"));
    section.append(current.items.length?referenceGrid(current.items,current.run_id):node("p","muted","此 Run 未冻结参考图片。"));
    container.append(section);
  }
  const next=node("details");next.dataset.scope="next";next.open=saved.next??!current;
  add(next,node("summary","","项目待用参考图（新建 Run 时冻结）"),referenceGrid(state.refs.items,null));
  const note=state.refs.route==="recolor"?
    "上色使用已配准的 RGBA PNG（每边最多 2048 像素），可选 1–6 个方向。仍需在 color-plan.json 人工填写投影框、颜色与耗材槽映射、未决面策略。":
    "必填项来自项目当前 Pipeline 的图片绑定，不影响已创建的 Run。";
  next.append(node("div","hint",note));
  for(const issue of state.refs.issues||[])next.append(node("p","hint warning",issue));
  container.append(next);
}
async function upload(path,file){
  if(!file||(file.type&&file.type!=="image/png")){toast("仅支持 PNG 格式。",true);return;}
  if(file.size>32*1024*1024){toast("单张图片不得超过 32 MiB。",true);return;}
  try{
    state.busy=true;
    const response=await api("/api/reference?"+params({project:state.project,path}),
     {method:"POST",headers:{"Content-Type":"image/png"},body:file});
    toast(path+" 已保存 · "+response.width+" × "+response.height+
      (response.unchanged?"（文件未变化）":response.archived_previous?"（旧文件已归档）":""));
    $("#referenceDetails").dataset.signature="";
    await refreshSession().catch(()=>toast("参考图已保存，但页面未刷新。",true));
  }catch(e){toast("上传失败："+e.message,true);}
  finally{state.busy=false;}
}
function renderAnalysis(container,analysis){
  const summary=analysis.summary||{};
  const metrics=[["网格对象","objects"],["面数","faces"],["连通组件","components"],
                 ["开放边","boundary_edges"],["非流形边","non_manifold_edges"],["退化面","degenerate_faces"]];
  container.append(node("div","divider"),node("div","subheading","几何分析摘要"));
  const grid=node("div","metrics");
  for(const [label,key] of metrics){
    if(summary[key]===undefined)continue;
    const item=node("div","metric");
    add(item,node("small","",label),node("strong","",Number(summary[key]).toLocaleString()));
    grid.append(item);
  }
  container.append(grid);
}
function renderPlan(container,plan){
  container.append(node("div","divider"),node("div","subheading","制造方案"));
  const decision=node("div","hint"+(plan.decision==="manual_required"?" warning":""),
    "决策："+(plan.decision||plan.unavailable||"未确定")+
    (plan.reason?" · "+plan.reason:""));
  container.append(decision);
  if(plan.blockers?.length){
    container.append(node("div","subheading","阻断原因"));
    const ul=node("ul","issue-list");
    plan.blockers.forEach(x=>ul.append(node("li","",x)));
    container.append(ul);
  }
  if(plan.operations?.length)container.append(node("p","muted","拟执行操作："+plan.operations.join("、")));
}
function renderArtifact(container,artifact){
  const ext=(artifact.path.split(".").pop()||"").toLowerCase();
  const row=node("div","file-row");
  const icon=node("span","file-icon",ext.toUpperCase().slice(0,4));
  const info=node("div","file-info");
  add(info,node("strong","",artifact.path),
      node("small","",size(artifact.bytes)+(artifact.valid===null?" · 打开时校验 SHA-256":
        artifact.valid?" · SHA-256 已核对":" · 文件已变化或缺失")));
  const actions=node("div","file-actions");
  if(artifact.valid!==false&&state.session.active_run){
    const base={project:state.project,run:state.session.active_run,path:artifact.path};
    if(["json","md","txt"].includes(ext)){
      const preview=node("button","","预览");
      preview.type="button";preview.onclick=()=>previewDocument(base);
      actions.append(preview);
    }
    const download=node("a","","下载");download.href="/api/artifact?"+params(base);
    download.setAttribute("download",artifact.path.split("/").pop());actions.append(download);
  }
  add(row,icon,info,actions);container.append(row);
}
async function previewDocument(paramsObj){
  try{
    const response=await api("/api/document?"+params(paramsObj));
    $("#documentTitle").textContent=response.path;
    let content=response.text;
    try{content=JSON.stringify(JSON.parse(content),null,2);}catch(_){}
    $("#documentText").textContent=content;
    $("#documentDialog").showModal();
  }catch(e){toast("报告无法打开："+e.message,true);}
}
async function refreshLogs(refresh){
  const logs=clear($("#logs"));
  const run=state.session?.active_run;
  if(!run){logs.append(node("p","muted","创建 Run 后将显示最近执行事件。"));return;}
  try{
    const result=await api("/api/logs?"+params({project:state.project,run}));
    if(refresh!==state.refreshSequence)return;
    $("#logCount").textContent=result.events.length+" 条";
    if(!result.events.length){logs.append(node("p","muted","目前没有记录到执行日志。"));return;}
    for(const x of result.events.slice(-26).reverse()){
      const line=node("div","log-item");
      const when=node("em","",x.timestamp?x.timestamp.slice(11,19):"—");
      const message=node("span",
       x.level==="ERROR"?"err":x.level==="WARNING"?"warn":"",
       (x.stage?"["+x.stage+"] ":"")+(x.event||x.message||"事件")+
       (x.reason?" · "+x.reason:""));
      add(line,when,message);logs.append(line);
    }
  }catch(e){if(refresh===state.refreshSequence)logs.append(node("p","muted","无法读取日志："+e.message));}
}
function newRequestId(){return [...crypto.getRandomValues(new Uint8Array(16))].map(n=>n.toString(16).padStart(2,"0")).join("");}
async function createRun(){
  if(!state.project||state.busy)return;
  const key="fdm.create:"+$("#workspacePath").textContent+":"+state.project;
  const pending=sessionStorage.getItem(key);
  if(!window.confirm(pending?"确认重试上次创建？已提交的 Run 将直接返回，不会重复创建。":
    "确认创建新的 Run？将快照当前参考图片与 Pipeline，历史运行不变。"))return;
  state.busy=true;$("#newRunButton").disabled=true;
  try{
    const requestId=pending||newRequestId();
    sessionStorage.setItem(key,requestId);
    const result=await api("/api/new-run",{method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({project:state.project,request_id:requestId})});
    sessionStorage.removeItem(key);
    toast("已确认 Run："+result.run_id+(result.warning?"（请刷新查看）":""));
    await refreshProjects().catch(()=>{});
    await refreshSession().catch(()=>toast("Run 已创建，但页面未刷新："+result.run_id,true));
  }catch(e){
    if(e.status===400)sessionStorage.removeItem(key);
    toast((e.status===400||e.status===409?"未能创建 Run：":"创建结果未确认，可重试上次请求：")+e.message,true);
  }
  finally{state.busy=false;$("#newRunButton").disabled=false;}
}
async function changeRun(event){
  if(!state.project||!event.target.value||state.busy)return;
  state.busy=true;
  try{
    await api("/api/select-run",{method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({project:state.project,run:event.target.value})});
    state.selectedStage=null;await refreshSession();
  }catch(e){toast("切换 Run 失败："+e.message,true);}
  finally{state.busy=false;}
}
$("#refreshButton").onclick=async()=>{try{await refreshProjects();await refreshSession();toast("已刷新");}catch(e){toast(e.message,true);}};
$("#newRunButton").onclick=createRun;
$("#runSelect").onchange=changeRun;
$("#closeDialog").onclick=()=>$("#documentDialog").close();
document.addEventListener("DOMContentLoaded",()=>{
  init();
  setInterval(async()=>{
    if(state.busy||state.refreshing||!state.project||!state.token||document.hidden)return;
    state.refreshing=true;
    try{await refreshSession();if(++state.refreshNumber%5===0)await refreshProjects();}
    catch(e){$("#lastUpdated").textContent="更新失败"; }
    finally{state.refreshing=false;}
  },7000);
});
