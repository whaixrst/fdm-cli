"use strict";

const STAGE_META = {
  split: {name:"拆件与装配",brief:"装配坐标",description:"检查各件位置、间隙与干涉。"},
  orient: {name:"打印方向",brief:"独立 STL",description:"比较六个方向的支撑估重与平台接触面积。"},
  cad: {name:"生成实体",brief:"CadQuery",description:"根据六项毫米尺寸生成转接头，保存源文件、STEP、STL 和三维预览。"},
  measure: {name:"尺寸复测",brief:"STEP / STL",description:"回读圆形截面和网格顶点，检查内外径、径向壁厚、插深、过渡高度和总高。"},
  generate:      {name:"模型生成",     brief:"参考图片 / ComfyUI / source.glb",description:"导入 GLB 或查看自动生成的模型，核对轮廓、比例和细节。"},
  source:        {name:"源 3MF",      brief:"人工导入原始 Bambu 工程",description:"在 Bambu Studio 确认单网格与实际耗材槽后导入原始工程。"},
  "color-plan":  {name:"上色方案",     brief:"配准 / 颜色到耗材槽 / 未决面",description:"选择局部区域或核对参考图投影范围，再指定目标耗材槽。"},
  recolor:       {name:"面级上色",     brief:"保留原始几何",description:"按人工审核过的方案上色；无法确定的面不能自动猜色。"},
  analyze:       {name:"几何分析",     brief:"Blender · 网格检测",description:"检查模型拓扑、连通组件、非流形边和制造风险。"},
  plan:          {name:"制造方案",     brief:"算子适用性与阻断原因",description:"根据分析与制造策略判断是否可以安全自动修改。"},
  manufacture:   {name:"制造处理",     brief:"Blender · 几何修改",description:"执行受支持、经过约束检查的几何操作。"},
  verify:        {name:"改造复检",     brief:"模型重新扫描与验证",description:"比较制造前后模型并检查几何结果。"},
  parts:         {name:"零件与耗材",   brief:"Parts GLB / 材质映射",description:"导出独立零件，记录材质与实际耗材的映射。"},
  package:       {name:"Bambu 工程",  brief:"核对工程与回执",description:"符合条件的单色模型可在制造交付中心生成工程草稿。请在 Bambu Studio 核对后确认。"},
  slice:         {name:"切片",         brief:"Bambu Studio · 刀路",description:"调用切片引擎生成 sliced.3mf。"},
  "slice-audit": {name:"切片审计",     brief:"G-code / 层与挤出统计",description:"检查当前 3MF 的真实刀路和逐盘基础挤出证据。"},
  review:        {name:"人工验收",     brief:"外观 / 颜色 / 支撑",description:"人工复核 Bambu 预览、材料与支撑，不自动批准。"}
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
const state = {token:null,projects:[],project:null,session:null,refs:null,runRefs:null,referenceSetup:null,
               repairedSource:null,repairAttempt:null,repairProgress:null,stageInfo:{},execution:null,
               validationRun:null,validation:null,drafts:{},
               job:null,jobId:null,jobTimer:null,
               selectedStage:null,busy:false,refreshing:false,refreshNumber:0,refreshSequence:0};
const viewerStore=new Map();
let currentViewerSeen=null;
let viewerScriptPromise=null;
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
  if(state.token)headers.set("X-FDM-Token",state.token||"");
  const response=await fetch(url,{...options,headers,cache:"no-store"});
  if(!response.ok){
    let reason="HTTP "+response.status;
    try{reason=(await response.json()).error||reason;}catch(_){}
    throw Object.assign(new Error(reason),{status:response.status});
  }
  return response.json();
}
function meta(stage){
  if(stage==="review"&&state.session?.assembly)return {name:"设计复核",brief:"装配与打印",description:"复核装配设计和方向建议，实际打印待验证。"};
  if(stage==="review"&&state.session?.cad)return {name:"设计确认",brief:"配合与尺寸",description:"检查转接头和复测结果。仅归档设计，不含切片或实物验证。"};
  const legacy=legacySteps[stage];
  if(legacy)return {name:legacy[0],description:legacy[1]};
  return STAGE_META[stage]||{name:"自定义步骤",description:"按项目配置执行，步骤标识为 "+stage};
}
function statusView(row,progress){
  if(row.id==="plan"&&progress.plan?.decision==="manual_required"&&
     row.id===progress.current_stage)return ["需要人工处理","alert"];
  if(row.status==="awaiting_review"&&!row.artifacts?.length)return ["待人工导入","alert"];
  return STATUS_META[row.status]||[row.status,"pending"];
}

function bindLocations(config){
  const dialog=$("#locationsDialog"), workspace=$("#workspaceInput");
  const error=$("#locationsError"), save=$("#saveLocations"), cancel=$("#cancelLocations");
  const open=()=>{
    workspace.value=config.workspace||config.suggested;
    error.textContent="";
    dialog.showModal();
  };
  cancel.hidden=!config.workspace;
  cancel.onclick=()=>dialog.close();
  dialog.oncancel=event=>{if(!config.workspace||save.disabled)event.preventDefault();};
  $("#openLocations").disabled=false;
  $("#openLocations").onclick=open;
  $("#locationsForm").onsubmit=async event=>{
    event.preventDefault();
    error.textContent="";
    save.disabled=cancel.disabled=true;
    try{
      await api("/api/workspace",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({workspace:workspace.value.trim()})});
      location.reload();
    }catch(e){
      error.textContent=e.message;
      save.disabled=cancel.disabled=false;
    }
  };
  if(!config.workspace)open();
}

async function init(){
  try{
    const bootstrap=await api("/api/bootstrap");
    state.token=bootstrap.token;
    $("#workspacePath").textContent=bootstrap.workspace||"尚未设置";
    bindLocations(bootstrap);
    if(!bootstrap.workspace)return;
    state.directoryKey=JSON.stringify([bootstrap.workspace,bootstrap.projects]);
    await refreshProjects();
    $("#lastUpdated").textContent="已连接";
  }catch(err){toast("连接失败："+err.message,true);$("#lastUpdated").textContent="连接失败";}
}
async function refreshProjects(){
  const result=await api("/api/projects");
  state.projects=result.projects;
  renderProjects();
  renderResume();
}
function renderProjects(){
  const container=$("#projects");
  const key=JSON.stringify([state.project,state.projects.map(p=>[p.id,p.title,projectLabel(p)])]);
  if(container.dataset.key===key)return;
  container.dataset.key=key;clear(container);
  $("#projectCount").textContent=String(state.projects.length);
  if(!state.projects.length)return add(container,node("div","sidebar-placeholder","暂无项目"));
  for(const project of state.projects){
    const btn=node("button","project-button"+(state.project===project.id?" selected":""));
    btn.type="button";
    const avatar=node("span","project-avatar",(project.title||project.id).slice(0,1).toUpperCase());
    const label=node("div","project-label");
    add(label,node("strong","",project.title||project.id),node("small","",projectLabel(project)));
    add(btn,avatar,label);
    btn.onclick=()=>selectProject(project.id).catch(e=>toast(e.message,true));
    container.append(btn);
  }
}
async function selectProject(projectId){
  if(state.busy)return;
  clearJobWatch();
  studio.close();
  $("#designHistory").open=false;
  clear($("#designList"));
  $("#designResult").textContent="";
  state.dialogue=null;
  $("#messageText").value="";
  $("#messageText").dataset.context="";
  state.project=projectId;
  state.session=null;
  $("#dashboard").classList.add("is-hidden");
  resetSelection();
  state.repairAttempt=null;
  state.repairedSource=null;
  state.repairProgress=null;
  state.stageInfo={};
  state.execution=null;
  state.validationRun=null;
  state.validation=null;
  state.drafts={};
  delete $("#stageDetails").dataset.formKey;
  renderProjects();
  await refreshSession();
}
async function refreshSession(){
  if(!state.project)return;
  const current=state.project;
  const refresh=++state.refreshSequence;
  const response=await api("/api/session?"+params({project:current}));
  if(current!==state.project||refresh!==state.refreshSequence)return;
  if(state.session?.active_run!==response.session.active_run)resetSelection();
  state.session=response.session;
  state.dialogue=response.dialogue;
  state.refs=response.references;
  state.runRefs=response.run_references;
  state.referenceSetup=response.reference_setup;
  state.repairedSource=response.repaired_source||null;
  state.repairProgress=response.repair_progress||null;
  state.stageInfo=response.stage_info||{};
  state.execution=response.execution||null;
  if(state.validationRun!==state.session.active_run){state.validationRun=null;state.validation=null;}
  const progress=state.session.progress;
  state.route=state.runRefs?.route||state.refs.route;
  state.groups=workflowGroups(progress,state.route,!!state.session.active_run);
  state.focus=state.session.active_run?(progress.current_stage||progress.stages.at(-1)?.id):"references";
  if(state.selectedStage===state.focus)state.selectedStage=null;
  renderDashboard();
  if(state.execution&&state.execution.status==="running"&&state.jobId!==state.execution.id){
    watchJob(state.execution.id,state.execution);
  }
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
  $("#projectBreadcrumb").textContent=$("#projectTitle").textContent;
  const cad=state.dialogue?.text_kind==="engineering";
  const box=["organizer","planetary","mechanical"].includes(state.dialogue?.text_kind);
  placeRecolorTask();
  renderGuidance(data.guidance);
  renderHarness(box);
  bindDelivery();
  const engineering=(cad||box)&&!data.active_run;
  $("#newRunButton").classList.toggle("is-hidden",renderReferenceIntake()||cad||box);
  $("#referencePanel").classList.toggle("is-hidden",cad||box);
  setupAssembly();
  setupCandidates();
  if(cad)renderCad();
  $("#dashboard").classList.toggle("engineering",engineering);
  $("#cadNotice").classList.toggle("is-hidden",!cad);
  $("#projectSubtitle").textContent=(project?projectLabel(project):state.project)+" · "+data.run_count+" 个版本";
  renderDialogue();
  studio.refresh();
  if(engineering)return;
  const warnings=data.warnings||[];
  $("#sessionWarnings").textContent=warnings.join(" · ");
  $("#sessionWarnings").classList.toggle("is-hidden",!warnings.length);
  $("#progressText").textContent=state.groups.filter(g=>g.done).length+" / "+state.groups.length;
  $("#currentStageName").textContent=state.groups.find(g=>g.active)?.name||(progress.total?"阶段已完成":"无法读取");
  $("#runStatus").textContent=versionStates[progress.status]||"查看详情";
  const current=progress.stages.find(row=>row.id===state.focus);
  const waiting=data.next?.action==="human_import_and_approve";
  const confirm=waiting&&(current?.artifacts?.length||isTextEvidenceStage(stageConfig(state.focus)||{}));
  $("#nextAction").textContent=confirm?"查看并确认":waiting&&state.focus==="color-plan"?"配置耗材颜色":actionLabel(data.next?.action);
  $("#nextAction").title=data.next?.reason||"";
  $("#stageCounter").textContent=state.groups.length+" 个阶段";
  $("#forkRecolor").classList.toggle("is-hidden",state.route!=="recolor"||
    !progress.stages.some(s=>s.id==="source"&&s.status==="approved"));
  $("#selectedDesign").textContent=data.selected_version?"已选 "+data.selected_version.slice(0,12):"尚未选择";
  if($("#designHistory").open&&$("#designHistory").dataset.run!==(data.active_run||""))loadDesigns();
  renderRunSelector(data);
  renderProgress(progress);
  renderStages(progress);
  renderDetails(progress);
  renderReferences();
}
function nativeRecolor(){
  return !!stageConfig("source")?.recolor_source;
}
function guidedPaint(){return stageConfig("recolor")?.paint_only===true;}
// Keep one live form in reading and keyboard order. Moving it only on a phase
// change preserves selected files, focus and scroll position during polling.
const taskHomes=new Map();
function placeTaskControl(id,destination){
  const panel=document.getElementById(id);
  if(destination&&panel.parentElement!==destination){
    const home=document.createComment(id);
    panel.before(home);taskHomes.set(id,home);destination.append(panel);
  }else if(!destination&&taskHomes.has(id)){
    taskHomes.get(id).replaceWith(panel);taskHomes.delete(id);
  }
}
function placeRecolorTask(){
  const prepare=!state.session.active_run&&state.refs.route==="recolor";
  const guided=prepare||guidedPaint()||(nativeRecolor()&&["source","color-plan"].includes(state.focus));
  const primary=guided?(prepare?"referencePanel":"stageInspector"):null;
  const slot=$("#recolorTask");
  for(const id of ["referencePanel","stageInspector"])placeTaskControl(id,id===primary?slot:null);
  const tools=$("#paintVersionTools");
  tools.hidden=!guided||prepare;
  for(const id of ["openDelivery","newRunButton","forkRecolor"])placeTaskControl(id,guided?tools:null);
  $("#dashboard").classList.toggle("recolor-intake",!!guided);
  $("#dashboard").classList.toggle("recolor-source",!!guided&&state.focus==="source");
  renderPaintSteps();
  const more=$("#recolorMore"),panels=$("#projectPanels");
  const key=JSON.stringify([state.project,state.session.active_run,!!guided]);
  if(more.dataset.key!==key){
    more.dataset.key=key;
    more.hidden=!guided;
    const expand=open=>{
      panels.hidden=!open;more.setAttribute("aria-expanded",String(open));
      more.textContent=open?"收起制作流程与项目记录":"查看制作流程与项目记录";
    };
    expand(!guided);more.onclick=()=>expand(panels.hidden);
  }
}

// Check a recorded source once per run and digest; late results cannot update
// a different project, run or form. The write path checks the bytes again.
function recolorSourceCheck(artifact){
  const project=state.project,run=state.session.active_run,source=artifact.sha256;
  const key=JSON.stringify([project,run,source]);
  if(state.drafts.sourceCheck?.key===key)return state.drafts.sourceCheck;
  const check=state.drafts.sourceCheck={key,status:"checking"};
  api("/api/recolor-source?"+params({project,run,source})).then(info=>{
    if(info.source_sha256!==source)throw new Error("源文件已变化");
    Object.assign(check,{status:info.compatible?"ready":"incompatible",info});
  }).catch(e=>Object.assign(check,{status:"error",error:e.message})).then(()=>{
    if(state.project!==project||state.session?.active_run!==run||state.drafts.sourceCheck!==check)return;
    if(["source","color-plan"].includes(state.selectedStage||state.focus))renderDetails(state.session.progress);
    studio.refresh();
  });
  return check;
}
function renderRecolorSource(container,row,cfg,artifact,check){
  const active=!state.selectedStage&&state.focus==="source";
  renderExecutionBanner(container);
  if(!artifact){
    if(active&&["pending","awaiting_review","failed"].includes(row.status)){
      renderImportForm(container,row,cfg,true);
    }else container.append(node("p","hint","此版本还没有登记源工程。"));
    return;
  }
  const button=(label,handler,primary=false)=>{
    const b=node("button","button"+(primary?" primary":""),label);b.type="button";b.onclick=handler;return b;
  };
  const again=()=>createRun({start:false,prompt:"创建新版本，重新选择 3MF？原版本及文件会保留。"});
  if(check.status==="checking"){
    container.append(node("p","hint","正在检查源工程的网格、打印实例和耗材槽…"));return;
  }
  if(check.status==="error"){
    add(container,node("p","hint warning","暂时无法核对本版源文件："+check.error),
      button("重新检查",()=>{delete state.drafts.sourceCheck;renderDetails(state.session.progress);}));
    return;
  }
  if(check.status==="incompatible"){
    add(container,node("h3","","这份工程不能直接上色"),node("p","hint warning",check.info.reason),
      node("p","","如果要查看或打印整套模型，请在 Bambu Studio 打开原工程。"),
      node("p","","如果只改一个零件，请在 Bambu Studio 的副本中只保留一个网格、一个打印实例，配置 2–8 个耗材槽，另存为未切片的 3MF。"));
    const actions=node("div","action-row");
    if(!state.selectedStage&&["source","color-plan"].includes(state.focus))actions.append(button("用新版本重新导入",again,true));
    const copy=node("a","button","下载原工程副本");
    copy.download="source.3mf";
    copy.href="/api/artifact?"+params({project:state.project,run:state.session.active_run,path:artifact.path});
    actions.append(copy);container.append(actions);
    return;
  }
  const info=check.info;
  add(container,node("h3","","已读取源工程"),node("p","hint",
    info.meshes+" 个网格 · "+info.instances+" 个打印实例 · "+info.colors.length+" 个耗材槽（"+info.colors.join("、")+"）"),
    node("p","",info.whole_paint?"工程已逐面涂色，可在下一步选择区域改色。":
      state.runRefs?.items?.some(i=>i.exists&&i.rgba&&!i.invalid)?"没有完整的整面涂装，可用本版本的透明参考图上色。":
      "工程没有完整的整面涂装，本版也没有可用的透明参考图。要按图上色，请在「查看制作流程与项目记录」的待用参考图中上传图片，再用新版本导入本工程。"));
  const details=node("details","source-preview");
  details.append(node("summary","","查看工程缩略图或下载原文件"));
  details.ontoggle=()=>{
    if(!details.open||details.childElementCount>1)return;
    renderPreviews(details,row,cfg,state.session.progress);renderArtifact(details,artifact);
  };
  container.append(details);
  if(active&&row.status==="awaiting_review"){
    renderApproveForm(container,row,cfg);
    container.append(button("换一个源工程",again));
  }else container.append(node("p","muted","源工程状态："+statusView(row,state.session.progress)[0]));
}
function renderDialogue(){
  const data=state.dialogue,list=$("#messages"),status=$("#dialogueStatus"),input=$("#messageText");
  const available=!!data?.context_id;
  const ask=$("#askLocal");
  ask.hidden=!(available&&data.pending_id&&data.local_model);
  ask.textContent="请本地模型回复 · "+(data?.local_model||"");
  input.disabled=!available;
  $("#messageForm button").disabled=!available;
  $("#agentCommand").textContent="fdm agent "+state.project+" context";
  if(!available){
    clear(list);
    list.dataset.context="";
    status.textContent="对话暂不可用，请检查本地会话文件。";
    return;
  }
  status.textContent=(data.pending_id?"需求已记录，等待外部 Agent 回复。":"本地记录 · 外部 Agent 可读取并回复。")+
    (data.count>data.messages.length?"仅显示最近 "+data.messages.length+" 条。":"");
  if(["organizer","planetary","mechanical"].includes(data.text_kind))status.textContent="记录修改方向后，重新生成计划并核对尺寸。";
  if(data.model_error)status.textContent=data.model_error;
  else if(!ask.hidden)status.textContent="可请求本地模型回复。建议需人工核对。";
  if(list.dataset.context===data.context_id)return;
  list.dataset.context=data.context_id;
  clear(list);
  const labels={requirement:"你",answer:"Agent 回复",clarify:"Agent 提问",proposal:"Agent 建议"};
  for(const row of data.messages){
    const card=node("article",row.role==="user"?"user-message":"agent-message");
    const source=row.binding?.run_id;
    const label=row.local_model?row.local_model+" · 待核对":labels[row.kind]||"历史消息";
    const heading=node("strong","",label+(source?" · 版本 "+source.slice(-8):""));
    heading.title=row.at+" "+(source||"");
    add(card,heading,node("p","",row.text));
    if(row.impact)card.append(node("small","","依赖此结果的步骤（含本步）："+row.impact.affected.map(s=>meta(s).name).join("、")));
    if(data.confirmable_id===row.id){
      const button=node("button","button primary","仅执行已审核的上色方案");
      button.onclick=()=>confirmProposal(row.id,data.context_id,data.binding.run_id);
      add(card,node("p","","本次仅上色，保留原始几何。切片、验收和发布不会自动执行。"),button);
    }
    if(data.proposal_result?.id===row.id){
      const result=data.proposal_result.status;
      card.append(node("p","","本次上色："+(STATUS_META[result]?.[0]||"请查看步骤")));
      if(result==="done"){
        const open=node("button","button","查看上色结果及报告");
        open.onclick=()=>{showStep("recolor");$("#stageDetails").scrollIntoView({block:"start"});};
        card.append(open);
      }
    }
    studio.attachLink(card,row);
    list.append(card);
  }
  list.scrollTop=list.scrollHeight;
}
$("#askLocal").onclick=async()=>{
  const data=state.dialogue,project=state.project;
  if(state.busy||!data?.pending_id||!data.local_model)return;
  if(!window.confirm("将初始需求、当前尺寸、选区摘要、最近 8 条对话和步骤状态发给本机 Ollama（"+data.local_model+"）？不会上传模型或参考图。"))return;
  const key=JSON.stringify(["fdm.suggest",state.directoryKey,project,data.context_id]);
  state.busy=true;
  $("#askLocal").disabled=true;
  $("#dialogueStatus").textContent="正在等待本地模型回复…";
  try{
    const id=sessionStorage.getItem(key)||newRequestId();
    sessionStorage.setItem(key,id);
    await api("/api/suggest",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({project,context_id:data.context_id,request_id:id})});
    sessionStorage.removeItem(key);
  }catch(e){toast("本地回复未完成："+e.message,true);}
  finally{
    state.busy=false;
    $("#askLocal").disabled=false;
    await refreshSession().catch(()=>toast("请刷新查看对话。",true));
  }
};
async function confirmProposal(message_id,context_id,run){
  if(state.busy||runningJob()||state.dialogue?.context_id!==context_id)return;
  if(!window.confirm("确认执行当前版本已审核的上色方案？只生成上色 3MF 和报告，不改几何，不切片。"))return;
  state.busy=true;
  try{
    const job=await api("/api/confirm-proposal",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({project:state.project,run,context_id,message_id,confirmed:true})});
    state.execution=null;
    state.selectedStage="recolor";
    watchJob(job.id,job);
    renderDetails(state.session.progress);
  }catch(e){toast("上色请求未确认："+e.message,true);await refreshSession().catch(()=>{});}
  finally{state.busy=false;}
}
$("#messageText").oninput=event=>{
  const field=event.target;
  if(!field.value||!field.dataset.context)field.dataset.context=state.dialogue?.context_id||"";
};
$("#messageForm").onsubmit=async event=>{
  event.preventDefault();
  const input=$("#messageText"),project=state.project,text=input.value.trim(),context=state.dialogue?.context_id;
  if(!text||!project||!context||state.busy)return;
  if(input.dataset.context&&input.dataset.context!==context&&
     !window.confirm("项目或对话已更新。确认将这条需求记录到最新上下文？"))return;
  const selection=studio.attachment();
  if(selection===false)return;
  const key=JSON.stringify(["fdm.message",state.directoryKey,project]);
  state.busy=true;
  input.readOnly=true;
  try{
    const previous=JSON.parse(sessionStorage.getItem(key)||"null");
    const same=previous?.text===text&&previous.context_id===context&&
      JSON.stringify(previous.selection)===JSON.stringify(selection);
    const payload=same?previous:{project,text,request_id:newRequestId(),context_id:context,selection};
    sessionStorage.setItem(key,JSON.stringify(payload));
    await api("/api/dialogue",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
    sessionStorage.removeItem(key);
    input.value="";
    input.dataset.context="";
    await refreshSession().catch(()=>toast("已记录，请刷新对话。"));
    if(selection&&state.dialogue?.pending_id===payload.request_id){
      if(state.dialogue.messages.at(-1)?.selection?.parts){
        studio.editMode(true);
        $("#gearPaint").scrollIntoView({block:"center"});
      }
      else await studio.preview();
    }
  }catch(e){
    if(e.status===400){sessionStorage.removeItem(key);await refreshSession().catch(()=>{});}
    toast("未确认记录结果："+e.message,true);
  }finally{state.busy=false;input.readOnly=false;}
};
function actionLabel(action){
  const labels={create_run:"新建版本",execute_pending_stage:"继续执行",human_import_and_approve:"等待人工导入",
    manual_manufacturing_required:"人工处理模型",review_repaired_run:"查看修复运行",
    approve_repaired_source:"确认修复模型",inspect_invalid_evidence:"检查产物证据",
    validate_run:"最终校验与发布",release_reviewed_run:"发布前复核",inspect_failed_stage:"排查失败",
    recover_stage_commit:"恢复阶段提交",
    inspect_ambiguous_submission:"检查 ComfyUI 队列",inspect_or_resume_existing:"检查执行或恢复"};
  return labels[action]||"查看详情";
}
function renderRunSelector(data){
  const select=$("#runSelect"),key=JSON.stringify([data.active_run,data.runs.map(r=>r.id)]);
  if(select.dataset.key===key&&select.value===(data.active_run||""))return;
  select.dataset.key=key;clear(select);
  if(!data.runs.length){
    const opt=new Option("尚未创建版本","");select.append(opt);select.disabled=true;
  }else{
    select.disabled=false;
    for(const r of data.runs)select.add(new Option("版本 "+r.id,r.id));
    select.value=data.active_run||"";
  }
}
function renderProgress(progress){
  const container=clear($("#progressRail"));
  for(const group of state.groups){
    const bar=node("span",group.failed?"failed":group.active?"current":group.done?"complete":"");
    bar.title=group.name;
    container.append(bar);
  }
}
function renderRecovery(container,row,next){
  if(row.id!==next.stage)return;
  if(next.retry_allowed){
    const interrupted=row.status==="running";
    container.append(node("div","hint warning",interrupted
      ?"阶段中断，重试前请确认外部进程已经停止。"
      :"自动阶段失败，请先查看日志并确认外部进程已经停止。"));
    renderRetryForm(container,row,interrupted);
  }else if(next.action==="inspect_ambiguous_submission"){
    container.append(node("div","hint warning","ComfyUI 提交状态未知，请检查外部队列，避免重复提交。"));
  }else if(next.action==="inspect_or_resume_existing"){
    container.append(node("div","hint warning","已有 ComfyUI 任务，请核对队列，使用 fdm resume 继续原任务。"));
  }
}

function renderDetails(progress){
  const screen=displayedStage(),row=progress.stages.find(x=>x.id===screen),guided=guidedPaint();
  const phase=state.groups.find(g=>g.rows.some(s=>s.id===screen));
  $("#stageHeading").textContent=$("#stageInspector").parentElement===$("#recolorTask")&&phase?
    "第 "+phase.number+" 步 · "+phase.name:"阶段详情";
  const container=$("#stageDetails"),intake=nativeRecolor()&&["source","color-plan"].includes(row?.id);
  const sourceRow=intake&&progress.stages.find(s=>s.id==="source");
  const artifact=sourceRow&&(row.id==="source"||(!state.selectedStage&&sourceRow.status==="approved"))&&
    sourceRow.artifacts?.find(a=>a.path==="source/source.3mf");
  const check=artifact?recolorSourceCheck(artifact):null;
  const stable=intake||(guided&&["recolor","slice"].includes(screen));
  const formKey=stable?JSON.stringify([state.project,state.session.active_run,state.focus,state.selectedStage,row,
    state.dialogue?.context_id,state.session.next,runningJob()?.id,check?.status]):"";
  if(formKey&&container.dataset.formKey===formKey)return;
  container.dataset.formKey=formKey;
  clear(container);
  currentViewerSeen=new Set();
  if((state.selectedStage||state.focus)==="references"){
    pruneViewers(currentViewerSeen);currentViewerSeen=null;
    if(!$("#referenceIntake").hidden){
      const prepare=node("button","button primary","前往素材准备");
      prepare.onclick=()=>$("#referencePanel").scrollIntoView({block:"start"});
      return add(container,node("h3","","准备素材"),node("p","hint","先选择手头已有的素材。"),prepare);
    }
    const open=node("button","button primary","查看参考素材");
    open.onclick=()=>{
      const scope=state.session.active_run?"run":"next";
      const panel=document.querySelector('#referenceDetails [data-scope="'+scope+'"]');
      if(panel){panel.open=true;panel.scrollIntoView({block:"center"});}
    };
    return add(container,node("h3","",state.route==="recolor"?"准备源工程":"准备参考图"),node("p","hint",state.session.active_run?
      "本版本的图片已固定。修改待用图片后，请新建版本。":state.route==="recolor"?
      "局部改色可直接新建版本并导入已涂装工程。按图上色请先上传对齐的透明参考图。":
      "在参考素材区检查图片要求，再点击「新建版本」。默认建模流程需要导入 GLB。"),open);
  }
  if(!row){pruneViewers(currentViewerSeen);currentViewerSeen=null;return add(container,node("p","muted","请先创建版本。"));}
  const info=meta(row.id),[status,kind]=statusView(row,progress);
  const cfg=stageConfig(row.id);
  const next=state.session?.next||{};
  if(intake&&(row.id==="source"||(check&&check.status!=="ready"))){
    renderRecolorSource(container,sourceRow,stageConfig("source"),artifact,check);
    pruneViewers(currentViewerSeen);currentViewerSeen=null;return;
  }
  if(guided&&row.id==="recolor"&&row.status==="done"){
    renderPaintResult(container,row,progress);
    pruneViewers(currentViewerSeen);currentViewerSeen=null;return;
  }
  const planReview=guided&&row.id==="color-plan"&&row.status==="awaiting_review"&&row.artifacts?.length;
  const pendingSlice=guided&&row.id==="slice"&&row.status==="pending";
  const head=node("div","details-head");
  const text=node("div");
  add(text,node("p","eyebrow",state.selectedStage?"浏览步骤":"当前步骤"),
       node("h3","",planReview?"核对配色方案":pendingSlice?"切片尚未开始":guided&&row.id==="recolor"&&row.status==="pending"?"配色方案已确认":info.name),
       node("p","",planReview?"请核对改色区域和目标耗材槽。此时还没有生成上色后的工程。":
         pendingSlice?"需要刀路时再切片。你也可以返回上色结果，下载未切片的工程。":info.description));
  add(head,text,node("span","tag "+kind,status));
  if(!(guided&&row.id==="color-plan"&&!row.artifacts.length&&!state.selectedStage))container.append(head);
  renderExecutionBanner(container);
  if(!state.selectedStage&&!intake)renderExecuteAction(container);
  const plan=row.artifacts?.find(a=>a.path==="color-plan/color-plan.json");
  const reviewLayout=planReview&&!state.selectedStage?node("div","paint-review-layout"):null;
  if(reviewLayout)container.append(reviewLayout);
  if(plan&&state.route==="recolor")renderRegionReview(reviewLayout||container,plan);
  if(state.route==="recolor"&&["slice-audit","review"].includes(row.id)){
    const audit=progress.stages.find(s=>s.id==="slice-audit"&&s.status==="done");
    const evidence=audit?.artifacts.find(a=>a.path==="slice-audit/slice-validation.json");
    if(evidence)renderMaterialReview(container,evidence.path);
  }
  if(!intake)renderPreviews(container,row,cfg,progress);
  if(state.session.assembly&&row.id==="review")renderAssemblyReview(container,progress);
  if(state.session.cad&&row.id==="review"){
    const report=progress.stages.find(s=>s.id==="measure")?.artifacts[0];
    if(report)renderDimensions(container,report);
  }

  if(state.selectedStage){
    container.append(node("p","hint","正在浏览其他步骤。返回当前步骤后可继续操作。"));
  }else{
    if(row.status==="failed"&&row.error)container.append(node("div","hint error",row.error));
    renderRecovery(container,row,next);
    const manualStage=!!cfg&&cfg.kind==="manual";
    const textEvidence=manualStage&&isTextEvidenceStage(cfg);
    const needsImport=manualStage&&!textEvidence&&(row.status==="pending"||row.status==="failed"||
      (row.status==="awaiting_review"&&!row.artifacts.length));
    const needsTextEvidence=textEvidence&&row.status==="awaiting_review"&&!row.artifacts.length;
    const textReviewPending=textEvidence&&!row.artifacts.length&&["pending","failed"].includes(row.status);
    if((row.status==="awaiting_review"&&!needsImport)||textReviewPending){
      const repaired=next.action==="approve_repaired_source" && row.id===next.stage;
      if(!planReview)container.append(node("div","hint warning",state.session.assembly?"请检查切面、装配间隙和各件打印方向。此版本仅供设计归档。":state.session.cad?"请核对九项尺寸和实际配合要求，修改尺寸需要新建版本。":repaired
        ?"修复后的 source.glb 已进入本版本。请查看上方渲染预览，确认后点击下方「人工确认通过」；网页不会自动批准。"
        :(textReviewPending
          ?"此人工验收阶段等待确认。请查看上方切片预览与上游产物，确认后点击下方「人工确认通过」；网页不会自动批准。"
          :(needsTextEvidence
            ?"此人工验收阶段等待确认。请查看上方切片预览与上游产物，确认后点击下方「人工确认通过」；网页不会自动批准。"
            :"此阶段产物等待人工确认。请查看上方渲染预览，确认后点击下方「人工确认通过」；网页不会自动批准，也不会绕过门禁。"))));
      renderApproveForm(reviewLayout||container,row,cfg);
    }
    if(needsImport)renderImportForm(container,row,cfg);
    if(next.action==="validate_run"||next.action==="release_reviewed_run")renderFinalActions(container,progress);
  }
  if(row.id==="analyze"&&progress.analysis)renderAnalysis(container,progress.analysis);
  if(row.id==="plan"&&progress.plan)renderPlan(container,progress.plan);
  if(row.id==="generate")renderGenerateSourceCandidate(container,progress);
  if(row.id==="slice-audit")container.append(node("div","hint","刀路审计属于结构与挤出证据检查，不等于实物打印已通过。"));
  if(intake&&!guided)renderPreviews(container,row,cfg,progress);
  if(guided&&row.id==="color-plan"){
    const extra=add(node("details","paint-extra"),node("summary","","查看原工程与本步文件"));
    extra.ontoggle=()=>{
      if(!extra.open||extra.childElementCount>1)return;
      renderPreviews(extra,row,cfg,progress);
      for(const a of row.artifacts)renderArtifact(extra,a);
    };
    container.append(extra);
    pruneViewers(currentViewerSeen);currentViewerSeen=null;return;
  }
  const divider=node("div","divider");container.append(divider);
  container.append(node("div","subheading","阶段产物"));
  if(!row.artifacts.length)container.append(node("p","muted","该阶段尚未生成已登记的产物。"));
  for(const artifact of row.artifacts)renderArtifact(container,artifact);
  if(!state.session.active_run){
    container.append(node("div","hint","尚无版本。上传参考图片后，点击顶部「新建版本」可将输入固定为本次执行快照。"));
  }
  pruneViewers(currentViewerSeen);
  currentViewerSeen=null;
}
function stageConfig(id){return (state.stageInfo||{})[id]||null;}
function runningJob(){
  if(state.job&&state.job.status==="running")return state.job;
  if(state.execution&&state.execution.status==="running")return state.execution;
  return null;
}
function renderExecutionBanner(container){
  const job=runningJob();
  if(!job)return;
  const box=node("div","action-card job-card");
  add(box,node("div","subheading","正在执行"),
      node("div","hint","版本 "+job.run_id+" 正在后台执行"+(job.until?("至「"+meta(job.until).name+"」为止"):"")+"；遇到人工关卡会停止，执行期间工作空间持写锁。"));
  const pre=node("pre","job-output",job.output||"等待输出…");
  pre.id="jobOutput";
  box.append(pre);container.append(box);
}
function renderExecuteAction(container){
  const next=state.session?.next||{};
  if(next.action!=="execute_pending_stage"||runningJob())return;
  const target=next.stage?meta(next.stage).name:"待处理阶段";
  const box=node("div","action-card");
  const row=node("div","action-row");
  const copy=node("div","action-copy");
  const paint=guidedPaint()&&next.stage==="recolor",slice=guidedPaint()&&next.stage==="slice";
  const binding=guidedPaint()?{project:state.project,run:state.session.active_run,expected_stage:next.stage,context_id:state.dialogue?.context_id}:null;
  add(copy,node("strong","",paint?"生成上色结果":slice?"开始前请核对机型、喷嘴和耗材":"下一步：继续执行"),
      node("small","",paint?"按已确认的方案生成上色 3MF 和报告，完成后停在切片前。":
        slice?"将调用本机 Bambu Studio 生成刀路并进行审计，到人工验收时停止。不会发送打印任务。":
        "将自动运行待处理阶段（当前为 "+target+"），并在下一人工确认、人工导入或制造方案关卡停止。"));
  const btn=node("button","button primary",paint?"仅执行上色":slice?"开始切片并审计":"继续执行");
  btn.type="button";btn.disabled=!!binding&&!binding.context_id;btn.onclick=()=>startExecution(binding);
  add(row,copy,btn);box.append(row);container.append(box);
}
async function startExecution(binding=null){
  if(!state.project||state.busy||runningJob())return;
  const run=state.session?.active_run;
  if(!run)return;
  if(binding){
    if(binding.project!==state.project||binding.run!==run||binding.expected_stage!==state.session.next?.stage||
       !binding.context_id||binding.context_id!==state.dialogue?.context_id)return toast("版本或步骤已更新，请重新核对。",true);
    const prompt=binding.expected_stage==="slice"?"现在开始切片并审计？请确认机型、喷嘴和耗材设置。不会发送打印任务。":
      binding.expected_stage==="recolor"?"仅执行已确认的配色方案？将生成上色工程，停在切片前。":"确认执行当前步骤："+meta(binding.expected_stage).name+"？";
    if(!window.confirm(prompt))return;
  }
  state.busy=true;
  try{
    const job=await api("/api/execute",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify(binding?{...binding,confirmed:true}:{project:state.project,run})});
    state.execution=null;state.job=job;
    if(state.session?.progress)renderDetails(state.session.progress);
    watchJob(job.id,job);
    toast(binding?.expected_stage==="recolor"?"已开始上色，完成后可查看结果。":"已开始执行，遇到下一人工关卡会自动停止");
  }catch(e){toast("无法开始执行："+e.message,true);await refreshSession().catch(()=>{});}
  finally{state.busy=false;}
}
function watchJob(jobId,initial){
  if(state.jobTimer){clearInterval(state.jobTimer);state.jobTimer=null;}
  state.jobId=jobId;
  state.job=initial||{id:jobId,status:"running",output:""};
  const tick=async()=>{
    if(state.jobId!==jobId)return;
    try{
      const job=await api("/api/job?"+params({id:jobId}));
      if(state.jobId!==jobId)return;
      state.job=job;
      const output=$("#jobOutput");
      if(output)output.textContent=job.output||"等待输出…";
      if(job.status!=="running"){
        clearInterval(state.jobTimer);state.jobTimer=null;state.jobId=null;
        toast(job.status==="done"?"阶段执行结束，已刷新状态":("阶段执行失败："+(job.error||"请查看日志")),job.status==="failed");
        await refreshSession().catch(()=>{});
        state.job=null;
      }
    }catch(e){
      if(state.jobId===jobId){
        clearInterval(state.jobTimer);state.jobTimer=null;state.jobId=null;state.job=null;
        toast("读取执行状态失败："+e.message,true);
      }
    }
  };
  tick();
  state.jobTimer=setInterval(tick,1200);
}
function isTextEvidenceStage(cfg){
  const outs=((cfg&&cfg.outputs)||[]).map(o=>String(o.path||"")).filter(Boolean);
  return outs.length===1&&/\.(md|txt)$/i.test(outs[0]);
}
function renderApproveForm(container,row,cfg,inline=false){
  const stage=row.id,project=state.project,run=state.session.active_run,context=state.dialogue?.context_id;
  const showText=isTextEvidenceStage(cfg)&&!(row.artifacts||[]).length;
  const source=stage==="source"&&nativeRecolor();
  const paintPlan=stage==="color-plan"&&guidedPaint();
  const draft=inline?{continue:false}:state.drafts[stage]||(state.drafts[stage]={text:"",continue:stage!=="color-plan"&&!source});
  const box=node("div","action-card");
  box.append(node("div","subheading",source?"核对这是不是你要上色的零件":paintPlan?"确认要改哪里、改成什么颜色":"人工确认关卡"));
  box.append(node("div","hint",source?"请核对零件和实际使用的耗材槽。确认后进入配置颜色。":paintPlan?"默认只保存方案审核记录，下一步可以单独执行上色。":inline?"请在模型上核对修改范围、孔位、保护面和尺寸。此次仅验收模型，尚未完成制造与切片检查。":state.session.assembly||state.session.cad?"确认后保存设计验收记录，未验证实际打印效果。":showText
    ?"请查看上方切片预览与上游产物，确认外观、颜色、支撑与打印设置后通过。可选填写验收记录，确认时会自动生成 "+((cfg.outputs||[])[0]?.path||"review.md")+"。"
    :"请先查看上方当前产物的渲染预览，确认外观、颜色和结构后再通过。确认会写入版本审计记录。"));
  let note=null;
  if(showText){
    const label=node("label","field");
    note=document.createElement("textarea");
    note.placeholder="人工验收记录（可选）：将写入 "+((cfg.outputs||[])[0]?.path||"review.md");
    note.maxLength=40000;note.value=draft.text||"";
    note.oninput=()=>{draft.text=note.value;};
    add(label,node("span","","验收记录（可选）"),note);
    box.append(label);
  }
  const contLabel=node("label","check-field");
  const cont=document.createElement("input");cont.type="checkbox";cont.checked=draft.continue!==false;
  cont.onchange=()=>{draft.continue=cont.checked;};
  add(contLabel,cont,node("span","",paintPlan?"确认后仅执行上色，停在切片前":"确认后自动继续执行后续自动阶段（遇到下一关卡停止）"));
  const btn=node("button","button primary",source?"确认源工程，配置颜色":paintPlan?"确认配色方案":"人工确认通过");
  btn.type="button";btn.disabled=!!runningJob();
  btn.onclick=async()=>{
    if(state.busy||runningJob())return;
    if(!context||project!==state.project||run!==state.session.active_run||context!==state.dialogue?.context_id)
      return toast("需求或版本变化，请重新核对",true);
    if(inline&&$("#messageText").value.trim())return toast("还有未发送的要求，请先核对",true);
    if(!window.confirm("确认通过版本 "+run.slice(-8)+" 的「"+meta(stage).name+"」？将记录为网页人工确认。"+
      (cont.checked?(paintPlan?"随后仅执行上色，不切片。":"随后执行自动阶段，到下一关停止。"):"本次不继续执行。")))return;
    state.busy=true;btn.disabled=true;
    let go=false;
    try{
      const payload={project,run,stage,context_id:context,continue:!!cont.checked};
      if(showText&&note&&note.value.trim())payload.text=note.value.trim();
      const result=await api("/api/approve",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify(payload)});
      delete state.drafts[stage];
      toast("已完成人工确认："+meta(stage).name);
      await refreshSession();
      const next=(result.session&&result.session.next)||state.session?.next||{};
      if(result.job){
        state.execution=null;state.job=result.job;
        if(state.session?.progress)renderDetails(state.session.progress);
        watchJob(result.job.id,result.job);
      }else{
        go=!guidedPaint()&&cont.checked&&next.action==="execute_pending_stage";
      }
    }catch(e){toast("确认失败："+e.message,true);}
    finally{state.busy=false;btn.disabled=false;}
    if(go)await startExecution();
  };
  if(!source)box.append(contLabel);
  box.append(btn);
  container.append(box);
}
function renderRetryForm(container,row,resume){
  const box=node("div","action-card");
  box.append(node("div","subheading",resume?"恢复中断阶段":"重试失败阶段"));
  const checkLabel=node("label","check-field");
  const check=document.createElement("input");check.type="checkbox";
  add(checkLabel,check,node("span","","我已确认该阶段对应的外部引擎/进程已经停止，可以归档未完成产物后重跑"));
  const btn=node("button","button primary",resume?"恢复并重跑":"重试此阶段");
  const binding=guidedPaint()?{expected_stage:row.id,context_id:state.dialogue?.context_id,confirmed:true}:{};
  const project=state.project,run=state.session.active_run;
  btn.type="button";btn.disabled=!!runningJob();
  btn.onclick=async()=>{
    if(state.busy||runningJob())return;
    if(!check.checked){toast("请先确认外部引擎/进程已停止",true);return;}
    if(!window.confirm("确认归档未完成产物并重跑阶段「"+meta(row.id).name+"」？"))return;
    state.busy=true;btn.disabled=true;
    try{
      const job=await api("/api/execute",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({project,run,retry:true,confirmed_stopped:true,...binding})});
      state.execution=null;state.job=job;
      if(state.session?.progress)renderDetails(state.session.progress);
      watchJob(job.id,job);
      toast(guidedPaint()&&row.id==="recolor"?"正在重新上色，完成后停在切片前。":"已开始重试，遇到下一关卡会自动停止");
    }catch(e){toast("重试失败："+e.message,true);}
    finally{state.busy=false;btn.disabled=false;}
  };
  box.append(checkLabel,btn);container.append(box);
}
function renderFinalActions(container,progress){
  if(runningJob())return;
  const run=state.session.active_run;
  const next=state.session?.next||{};
  const box=node("div","action-card");
  box.append(node("div","subheading","最终校验与发布"));
  box.append(node("div","hint","所有阶段已完成。先运行最终校验确认全部产物哈希与证据一致，通过后可在此发布版本。"));
  const validateBtn=node("button","button","运行最终校验");
  validateBtn.type="button";validateBtn.disabled=!!state.busy;
  validateBtn.onclick=async()=>{
    if(state.busy)return;
    state.busy=true;validateBtn.disabled=true;
    try{
      const response=await api("/api/validate",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({project:state.project,run})});
      state.validationRun=run;state.validation=response.validation;
      toast(response.validation.ok?"最终校验通过":"最终校验未通过，请查看问题",!response.validation.ok);
      if(state.session?.progress)renderDetails(state.session.progress);
    }catch(e){toast("校验失败："+e.message,true);}
    finally{state.busy=false;validateBtn.disabled=false;}
  };
  box.append(validateBtn);
  if(state.validationRun===run&&state.validation){
    const v=state.validation;
    box.append(node("div","hint"+(v.ok?"":" error"),
      (v.ok?"校验通过":"校验未通过")+" · 等级 "+(v.validation_grade||"—")+
      (v.issues?.length?" · 问题："+v.issues.slice(0,6).join("；"):"")));
  }
  if(next.action==="release_reviewed_run"||(state.validationRun===run&&state.validation?.ok)){
    const fdraft=state.drafts["__release"]||(state.drafts["__release"]={version:"v1.0",include:false});
    const form=node("div","form-grid");
    const vLabel=node("label","field");
    const version=document.createElement("input");version.type="text";version.placeholder="版本号，例如 v1.0";
    version.value=fdraft.version||"v1.0";version.oninput=()=>{fdraft.version=version.value;};
    add(vLabel,node("span","","发布版本号"),version);
    const evLabel=node("label","check-field");
    const ev=document.createElement("input");ev.type="checkbox";ev.checked=!!fdraft.include;
    ev.onchange=()=>{fdraft.include=ev.checked;};
    add(evLabel,ev,node("span","","包含离线可复核证据包（--include-evidence）"));
    const relBtn=node("button","button primary","发布版本");
    relBtn.type="button";
    relBtn.onclick=async()=>{
      if(state.busy)return;
      if(!version.value.trim()){toast("请填写版本号（如 v1.0）",true);return;}
      if(!window.confirm("确认发布版本 "+version.value.trim()+"？发布会生成不可覆盖的 Release 目录。"))return;
      state.busy=true;relBtn.disabled=true;
      try{
        const result=await api("/api/release",{method:"POST",headers:{"Content-Type":"application/json"},
          body:JSON.stringify({project:state.project,run,version:version.value.trim(),include_evidence:ev.checked})});
        toast("已发布："+result.version);
        await refreshProjects().catch(()=>{});
      }catch(e){toast("发布失败："+e.message,true);}
      finally{state.busy=false;relBtn.disabled=false;}
    };
    box.append(form);form.append(vLabel,evLabel);box.append(relBtn);
  }
  container.append(box);
}
function previewableArtifact(artifact){
  const ext=(String(artifact.path).split(".").pop()||"").toLowerCase();
  return ["glb","3mf","png","jpg","jpeg"].includes(ext);
}
function loadViewerScript(src){
  return new Promise((resolve,reject)=>{
    if([...document.scripts].some(item=>item.dataset.fdmSrc===src&&item.dataset.loaded==="true")){resolve();return;}
    const script=document.createElement("script");
    script.src=src;script.async=false;script.dataset.fdmSrc=src;
    script.onload=()=>{script.dataset.loaded="true";resolve();};
    script.onerror=()=>{script.remove();reject(new Error("无法加载 "+src));};
    document.head.append(script);
  });
}
function ensureViewerLib(){
  if(window.FdmViewer&&window.FdmThree)return Promise.resolve();
  if(!viewerScriptPromise){
    viewerScriptPromise=loadViewerScript("/vendor/fdm-three.js")
      .then(()=>loadViewerScript("/viewer.js"))
      .catch(err=>{viewerScriptPromise=null;throw err;});
  }
  return viewerScriptPromise;
}
function pruneViewers(seen){
  for(const [key,entry] of [...viewerStore]){
    if(seen&&seen.has(key))continue;
    entry.disposed=true;
    try{entry.controller?.dispose();}catch(err){/* ignore */}
    viewerStore.delete(key);
  }
}
function acquireViewer(key,{placeholder,prepare,fallback}){
  if(currentViewerSeen)currentViewerSeen.add(key);
  if(viewerStore.has(key))return viewerStore.get(key).element;
  const element=node("div","viewer-host");
  element.append(node("div","viewer-waiting",placeholder||"正在准备 3D 预览…"));
  const entry={key,element,controller:null,disposed:false};
  viewerStore.set(key,entry);
  Promise.resolve().then(prepare).then(config=>ensureViewerLib().then(()=>config)).then(config=>{
    if(entry.disposed||viewerStore.get(key)!==entry)return;
    if(!window.FdmViewer)throw new Error("3D 查看器脚本未就绪");
    entry.element.replaceChildren();
    try{
      entry.controller=window.FdmViewer.mount(entry.element,config);
    }catch(err){
      entry.element.replaceChildren();
      entry.element.append(node("div","hint warning","3D 预览初始化失败："+(err.message||String(err))));
      if(fallback){try{entry.element.append(fallback(err.message||String(err)));}catch(_){}}
    }
  }).catch(err=>{
    if(entry.disposed||viewerStore.get(key)!==entry)return;
    entry.element.replaceChildren();
    entry.element.append(node("div","hint warning","3D 预览暂不可用："+(err.message||String(err))));
    if(fallback){try{entry.element.append(fallback(err.message||String(err)));}catch(_){}}
  });
  return element;
}
function artifactModelUrl(path){
  return "/api/model?"+params({project:state.project,run:state.session.active_run,path});
}
function previewViewUrl(path,view){
  return "/api/preview?"+params({project:state.project,run:state.session.active_run,path,view});
}
const PREVIEW_VIEWS=[["front","正面 0°"],["left","左侧 90°"],["back","背面 180°"],["right","右侧 270°"]];
function fourViewGrid(path,label,urlBuilder){
  const grid=node("div","view-grid");
  for(const [view,viewLabel] of PREVIEW_VIEWS){
    const card=node("div","view-card");
    const box=node("div","view-image");
    const img=node("img");
    img.alt=(label||path)+" · "+viewLabel;
    img.loading="lazy";
    img.src=urlBuilder?urlBuilder(view):previewViewUrl(path,view);
    img.onerror=()=>box.replaceChildren(node("span","muted","预览不可用"));
    box.append(img);
    const foot=node("div","view-footer");
    add(foot,node("strong","",viewLabel),node("small","",label||path));
    add(card,box,foot);grid.append(card);
  }
  return grid;
}
function fallbackForArtifacts(items,reason){
  const wrap=node("div","viewer-fallback-content");
  for(const item of items){
    if(items.length>1)wrap.append(node("div","subheading",item.label||item.path));
    wrap.append(fourViewGrid(item.path,item.label,item.urlBuilder));
  }
  return wrap;
}
function isPartsGlbPath(path){return /^parts\/parts\/part-\d+\.glb$/i.test(String(path||""));}
async function loadPartsMetadata(){
  try{
    const doc=await api("/api/document?"+params({project:state.project,run:state.session.active_run,path:"parts/parts.json"}));
    const manifest=JSON.parse(doc.text||"{}");
    const byName=new Map();
    const filaments=manifest.filaments||{};
    for(const part of (manifest.parts||[])){
      const filename=String(part.path||"").split("/").pop();
      const material=(part.materials||[])[0]||{};
      const filamentId=material.filament_id||"";
      const filament=filaments[filamentId]||{};
      const bits=[part.id||filename];
      if(filamentId)bits.push(filamentId);
      if(material.name)bits.push(material.name);
      if(filament.material)bits.push(filament.material);
      byName.set(filename,{label:bits.join(" · "),color:filament.color_hex||"#9fb3c8"});
    }
    return byName;
  }catch(err){return new Map();}
}
function renderPartsPreview(container,partsEntries){
  const artifacts=partsEntries.map(entry=>entry.artifact).sort((a,b)=>a.path.localeCompare(b.path));
  const baseModels=artifacts.map(artifact=>{
    const filename=String(artifact.path).split("/").pop();
    return {url:artifactModelUrl(artifact.path),label:filename,color:"#9fb3c8",filename};
  });
  const key=JSON.stringify(["parts",baseModels.map(model=>model.url)]);
  const fallbackItems=artifacts.map(artifact=>{
    const filename=String(artifact.path).split("/").pop();
    return {path:artifact.path,label:filename};
  });
  const fallback=reason=>fallbackForArtifacts(fallbackItems,reason);
  const prepare=async()=>{
    const metadata=await loadPartsMetadata();
    const models=baseModels.map(model=>{
      const info=metadata.get(model.filename);
      return {...model,label:info?info.label:model.filename,color:info?info.color:model.color};
    });
    return {models,fallback,downloadName:"parts-composite.png"};
  };
  const section=node("div","preview-section");
  section.append(node("div","subheading","打印分色组合预览 · Parts（"+artifacts.length+" 件）"));
  section.append(acquireViewer(key,{placeholder:"正在准备 Parts 3D 组合预览…",prepare,fallback}));
  section.append(node("div","hint","浏览器内按原始坐标叠加显示 Parts 零件，图例颜色来自零件耗材映射；勾选图例可切换单件，拖动旋转、滚轮缩放、右键平移。WebGL 不可用时自动回退 Blender 四视图。"));
  container.append(section);
}
function renderGlbPreview(container,artifact,prefix){
  const url=artifactModelUrl(artifact.path);
  const filename=String(artifact.path).split("/").pop();
  const models=[{url,label:filename,color:"#9fb3c8"}];
  const key=JSON.stringify(["glb",url]);
  const fallback=reason=>fallbackForArtifacts([{path:artifact.path,label:filename}],reason);
  const section=node("div","preview-section");
  section.append(node("div","subheading",prefix+"3D 交互预览 · "+artifact.path));
  section.append(acquireViewer(key,{
    placeholder:"正在准备 3D 预览 · "+filename+"（"+(artifact.bytes?size(artifact.bytes):"GLB")+"）…",
    prepare:()=>({models,fallback,downloadName:filename.replace(/\.[^.]+$/,"")+".png"}),
    fallback
  }));
  section.append(node("div","hint","由浏览器内本地 WebGL（离线 three.js）渲染，支持旋转/缩放/平移、视角预设、线框与截图；首次需解析模型，不会修改版本产物。失败时自动回退静态四视图。"));
  container.append(section);
}
async function renderMaterialReview(container,path){
  const box=node("div","action-card");
  container.append(box);
  try{
    const report=await api("/api/artifact?"+params({project:state.project,run:state.session.active_run,path}));
    if(!box.isConnected)return;
    const data=report.materials;
    if(data?.schema!=="fdm.recolor.materials.v1"||data.embedded_mesh_and_paint_match!==true){
      box.append(node("p","hint warning","此报告没有逐面颜色和对象用料复核记录，请在拓竹软件中检查切片。"));
      return;
    }
    box.append(node("div","subheading","切片用料核对"),
      node("p","hint",`Bambu Studio ${data.studio_version} · ${data.profile.printer_settings_id} · ${data.profile.print_settings_id}`));
    for(const slot of data.filament_slots){
      const grams=data.estimated_g_by_object_slot[slot.slot];
      if(grams!=null)box.append(node("p","",`槽 ${slot.slot} · ${slot.color_hex} · ${slot.preset} · 预计 ${grams} g`));
    }
    box.append(node("p","hint","切片包中的网格和逐面颜色与上色工程一致。请在拓竹软件中核对实际走线、颜色与 AMS 映射，缩略图可能保留旧颜色。"));
  }catch(e){box.textContent="无法读取切片用料记录："+e.message;}
}

function renderPaintResult(container,row,progress){
  const model=row.artifacts.find(a=>a.path==="recolor/model.3mf");
  const report=row.artifacts.find(a=>a.path==="recolor/color-report.json");
  container.append(node("h3","","上色结果"));
  if(!model||model.valid===false||!report||report.valid===false){
    container.append(node("p","hint warning","本版上色工程或颜色报告缺失、已变化。请展开项目记录核对产物。"));return;
  }
  const base={project:state.project,run:state.session.active_run};
  const actions=node("div","paint-actions");
  const download=node("a","button primary","下载上色 3MF");
  download.href="/api/artifact?"+params({...base,path:model.path,sha256:model.sha256});download.download="model.3mf";
  const read=node("button","button","查看颜色报告");
  read.onclick=()=>previewDocument({...base,path:report.path,sha256:report.sha256});
  actions.append(download,read);
  if(state.focus==="slice"&&state.session.next?.stage==="slice"){
    const next=node("button","button","查看切片步骤");
    next.onclick=()=>showStep("slice");actions.append(next);
  }
  const slice=progress.stages.find(s=>s.id==="slice");
  const options=node("div","paint-result-options"),preview=node("div","paint-result-view");
  container.append(add(node("div","paint-result-layout"),preview,options));
  options.append(node("p","hint",slice?.status==="pending"?"本版已生成上色工程，切片尚未开始。可先旋转预览或下载检查。":
    "这里显示本版本生成的上色工程。切片和刀路审计的状态见「切片验收」。"));
  const facts=node("p","paint-facts","正在读取本版颜色报告…");
  options.append(facts,actions);
  const recorded=(stage,path)=>progress.stages.find(s=>s.id===stage)?.artifacts?.find(a=>a.path===path)?.sha256;
  api("/api/artifact?"+params({...base,path:report.path,sha256:report.sha256})).then(data=>{
    if(!facts.isConnected)return;
    if(data.schema!=="fdm.recolor.report.v1"||data.project_sha256!==model.sha256||
       data.source_sha256!==recorded("source","source/source.3mf")||data.plan_sha256!==recorded("color-plan","color-plan/color-plan.json")||
       !Number.isInteger(data.face_count))throw new Error("报告与本版源工程、配色方案或上色文件不一致");
    facts.textContent="模型共 "+data.face_count.toLocaleString()+" 个面"+
      (data.method==="named-facet-overrides"&&Number.isInteger(data.changed_faces)&&Number.isInteger(data.protected_faces)&&data.protected_faces_changed===0?
        " · 已改色 "+data.changed_faces.toLocaleString()+" 面 · 保持原色的保护区 "+data.protected_faces.toLocaleString()+" 面":"");
  }).catch(e=>{if(facts.isConnected)facts.textContent="暂时无法核对改色统计："+e.message;});
  renderPreviews(preview,row,stageConfig(row.id),progress);
}
function renderPreviews(container,row,cfg,progress){
  if(!state.session?.active_run)return;
  const entries=[];
  const seenPaths=new Set();
  const collect=(artifact,source)=>{
    if(!artifact||!previewableArtifact(artifact)||seenPaths.has(artifact.path))return;
    seenPaths.add(artifact.path);
    entries.push({artifact,source});
  };
  for(const artifact of (row.artifacts||[]))collect(artifact,null);
  if(cfg&&cfg.kind==="manual"){
    for(const input of (cfg.inputs||[])){
      const up=(progress.stages||[]).find(s=>s.id===input.from_stage);
      for(const artifact of (up?.artifacts||[]))collect(artifact,input.from_stage);
    }
  }
  if(!entries.length)return;
  let partsRendered=false;
  for(const {artifact,source} of entries){
    const ext=(String(artifact.path).split(".").pop()||"").toLowerCase();
    if(ext==="glb"&&isPartsGlbPath(artifact.path)){
      if(partsRendered)continue;
      partsRendered=true;
      renderPartsPreview(container,entries.filter(entry=>isPartsGlbPath(entry.artifact.path)));
      continue;
    }
    if(ext==="glb"){
      const prefix=source?("上游 "+meta(source).name+" · "):"";
      renderGlbPreview(container,artifact,prefix);
      continue;
    }
    const prefix=source?("上游 "+meta(source).name+" · "):"";
    const section=node("div","preview-section");
    if(ext==="3mf"&&artifact.path==="recolor/model.3mf"&&state.route==="recolor"){
      const url="/api/paint-preview?"+params({project:state.project,run:state.session.active_run,source:artifact.sha256});
      const fallback=()=>node("p","hint warning","无法预览整面涂装，请在拓竹软件中查看工程。");
      section.append(node("div","subheading","模型上色结果"),
        acquireViewer(url,{placeholder:"正在读取各面的耗材颜色…",fallback,
          prepare:()=>({models:[{url,label:"上色模型"}],fallback,downloadName:"paint.png"})}),
        node("p","hint","按工程耗材槽显示局部网格颜色。请在拓竹软件中核对摆放、实际耗材和切片。"));
      if(progress.stages.some(s=>s.id==="recolor"&&s.status==="done")){
        const branch=node("button","button","基于上色结果继续改色");
        branch.onclick=()=>forkRecolor(null,true);
        section.append(branch);
      }
      container.append(section);
      continue;
    }
    if(ext==="3mf"&&artifact.path==="source/source.3mf"&&!$("#studio").hidden){
      section.append(node("p","hint","可在三维视窗中查看模型；实际摆放和耗材请在 Bambu Studio 中核对。"));
    }else if(ext==="3mf"){
      section.append(node("div","subheading",prefix+"3MF 工程缩略图 · "+artifact.path));
      const card=node("div","view-grid preview-single");
      const box=node("div","view-card");
      const image=node("div","view-image");
      const img=node("img");
      img.alt=artifact.path;
      img.loading="lazy";
      img.src=previewViewUrl(artifact.path,"");
      img.onerror=()=>image.replaceChildren(node("span","muted","预览不可用"));
      image.append(img);
      const foot=node("div","view-footer");
      add(foot,node("strong","",artifact.path),node("small","","3MF 内嵌预览"));
      add(box,image,foot);card.append(box);section.append(card);
      section.append(node("div","hint","工程缩略图可能仍是上色前的颜色。请在拓竹软件中重新打开工程，核对实际颜色和切片。"));
    }else{
      section.append(node("div","subheading",prefix+"图像预览 · "+artifact.path));
      const grid=node("div","view-grid preview-single");
      const card=node("div","view-card");
      const image=node("div","view-image");
      const img=node("img");
      img.alt=artifact.path;
      img.loading="lazy";
      img.src=previewViewUrl(artifact.path,"");
      img.onerror=()=>image.replaceChildren(node("span","muted","预览不可用"));
      image.append(img);
      const foot=node("div","view-footer");
      add(foot,node("strong","",artifact.path),node("small","","图像预览"));
      add(card,image,foot);add(grid,card);section.append(grid);
    }
    container.append(section);
  }
}
function renderImportForm(container,row,cfg,source=false){
  const stage=row.id;
  const outputs=(cfg.outputs||[]).map(o=>o.path).filter(Boolean);
  if(!outputs.length)return;
  const colorPlan=stage==="color-plan"&&nativeRecolor();
  const box=node("div",colorPlan&&guidedPaint()?"paint-form":"action-card");
  if(!colorPlan||!guidedPaint())box.append(node("div","subheading",source?"选择要上色的 3MF 工程":colorPlan?"准备上色方案":"人工导入产物"));
  if(!colorPlan||!guidedPaint())box.append(node("div","hint",source?"请从 Bambu Studio 保存未切片的工程：1 个网格、1 个打印实例、2–8 个耗材槽。":
    colorPlan?"选择要改色的区域，或根据本版参考图指定耗材颜色。如果已有方案，可直接导入 color-plan.json。":(row.status==="awaiting_review"
    ?"此阶段已停在人工关卡，但还没有导入产物。"
    :"此阶段需要人工准备产物。")+"请选择："+outputs.join("、")+"。导入后仍停在待确认，需要人工审核。"));
  const input=document.createElement("input");input.type="file";input.multiple=outputs.length>1;
  const accept=outputs.map(p=>"."+String(p).split(".").pop().toLowerCase()).filter(x=>x.length>1).join(",");
  if(accept)input.accept=accept;
  const chosen=node("div","file-chosen","尚未选择文件");
  const feedback=node("div","hint warning");feedback.hidden=true;feedback.setAttribute("role","status");
  const warn=message=>{feedback.hidden=false;feedback.textContent=message;};
  input.setAttribute("aria-label",source?"选择 3MF 源工程":"选择要导入的文件");
  input.onchange=()=>{feedback.hidden=true;input.classList.toggle("has-file",!!input.files.length);chosen.textContent=[...input.files].map(f=>f.name).join("、")||"尚未选择文件";};
  const btn=node("button","button primary",source?"检查并导入":"导入并等待确认");
  btn.type="button";btn.disabled=!!runningJob();
  btn.onclick=async()=>{
    if(state.busy||runningJob())return;
    let files=[...input.files];
    if(files.length===1&&outputs.length===1&&["source","generate","package"].includes(stage)
       &&files[0].name.toLowerCase().endsWith("."+outputs[0].split(".").pop())){
      files=[new File(files,outputs[0])];
    }
    if(!files.length){warn("请先选择文件。");input.focus();return;}
    if(source&&!input.files[0].name.toLowerCase().endsWith(".3mf")){warn("请选择未切片的 .3mf 工程文件。");return;}
    const names=files.map(f=>f.name);
    const missing=outputs.filter(p=>!names.includes(p));
    if(missing.length){toast("缺少声明的产物："+missing.join("、"),true);return;}
    const extra=names.filter(p=>!outputs.includes(p));
    if(extra.length){toast("只能导入声明的产物："+outputs.join("、"),true);return;}
    if(!window.confirm(source?"将「"+input.files[0].name+"」导入当前版本？检查通过后可核对源工程。":
      "确认把 "+names.join("、")+" 导入为阶段「"+meta(stage).name+"」的产物？导入不会自动批准。"))return;
    state.busy=true;btn.disabled=true;
    feedback.hidden=true;
    if(source)btn.textContent="正在检查工程…";
    try{
      const form=new FormData();
      form.append("project",state.project);form.append("run",state.session.active_run);form.append("stage",stage);
      files.forEach(f=>form.append("files",f,f.name));
      await api("/api/import",{method:"POST",body:form});
      toast("已导入，等待人工确认："+meta(stage).name);
      await refreshSession().catch(()=>warn("文件已导入，请点击刷新查看。"));
    }catch(e){
      warn("未能导入："+e.message+(source&&e.status===400?" 请重新选择文件，可继续使用这个版本。":""));
    }finally{state.busy=false;btn.disabled=false;if(source)btn.textContent="检查并导入";}
  };
  if(stage==="color-plan")renderColorEditor(box,input,btn);
  if(colorPlan){
    const files=add(node("details","paint-extra"),node("summary","","导入已有的方案文件"),input,chosen,btn);
    box.append(files,feedback);
  }else box.append(input,chosen,btn,feedback);
  container.append(box);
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
        if(record.exists&&!window.confirm("替换 "+label+"？旧图将归档，已创建的版本不会改变。"))return;
        await upload(record.path,file);
      });
      labelEl.append(input);foot.append(labelEl);
    }
    add(card,preview,foot);grid.append(card);
  }
  return grid;
}
function openReferenceInputs(withCandidates=false, scroll=true){
  const next=$("#referenceDetails [data-scope='next']");
  if(next){next.open=true;if(scroll)next.scrollIntoView({block:"start"});}
  if(withCandidates)$("#candidatePanel").open=true;
}
function renderReferenceIntake(){
  const panel=$("#referenceIntake"),advanced=$("#referenceAdvanced");
  const project=state.project,mode=state.referenceSetup;
  const recolor=state.refs.route==="recolor"&&!state.session.run_count;
  const visible=!!mode||recolor;
  panel.hidden=!visible;
  advanced.hidden=!mode;
  $("#referenceHeading").textContent=recolor?"第 1 步 · 导入模型":visible?"准备素材":"参考素材";
  if(!visible){delete panel.dataset.project;return false;}

  const choose=$("#referenceMode"),save=$("#saveReferenceMode"),status=$("#referenceModeStatus");
  const manual=mode==="manual";
  if(panel.dataset.project!==project){
    panel.dataset.project=project;
    advanced.open=false;
    status.textContent="";
  }
  if(advanced.dataset.mode!==mode||!advanced.open){
    choose.value=mode||"manual";
    advanced.dataset.mode=mode||"";
  }
  const canSave=()=>{save.disabled=choose.value===mode;};
  choose.onchange=canSave;
  canSave();
  save.onclick=async()=>{
    if(state.busy||choose.value===mode)return;
    state.busy=save.disabled=true;
    status.textContent="";
    try{
      const result=await api("/api/reference-workflow",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({project,mode:choose.value,expected:mode})});
      try{
        await refreshSession();
        status.textContent="流程已更新。";
        if(result.mode!=="manual")openReferenceInputs(false,false);
      }catch(e){status.textContent="流程已保存，请刷新页面查看。";}
    }catch(e){status.textContent=e.message;}
    finally{state.busy=false;if(state.referenceSetup===mode)canSave();}
  };
  $("#intakeHint").textContent=recolor?
    "点击「导入 3MF 源工程」创建版本，随后在这里选择文件。支持未切片的拓竹工程：1 个网格、1 个打印实例、2–8 个耗材槽。局部改色可直接使用已有涂装；按图上色请先上传参考图。":
    manual?"已有 GLB 可以直接导入。只有图片时，可以先生成并比较轮廓草模。":
    "先上传当前流程要求的参考图，再确认开始建模。";
  const model=$("#intakeModel"),pictures=$("#intakePictures");
  model.textContent=recolor?"导入 3MF 源工程":manual?"导入已有 GLB":mode==="comfy"?"用 ComfyUI 生成模型":"按工作空间流程开始";
  model.onclick=()=>createRun({start:!!mode&&!manual,expectedMode:mode||undefined,
    prompt:recolor?"创建首个版本以导入未切片的 3MF？":manual?"创建首个版本以导入 GLB？":
      "确认按当前流程创建版本并开始？将使用已准备的素材。"});
  pictures.textContent=recolor?"先上传参考图":manual?"从参考图生成":"上传所需参考图";
  pictures.onclick=()=>openReferenceInputs(manual,!recolor);
  return true;
}
function renderReferences(){
  const container=$("#referenceDetails");
  const signature=JSON.stringify([state.project,state.refs,state.runRefs]);
  if(container.dataset.signature===signature)return; // Do not re-download images on every poll.
  const saved=container.dataset.project===state.project?
    Object.fromEntries([...container.querySelectorAll("details")].map(x=>[x.dataset.scope,x.open])):{};
  clear(container);container.dataset.signature=signature;container.dataset.project=state.project;
  const current=state.runRefs;
  if(current){
    const section=node("details");section.dataset.scope="run";section.open=saved.run??false;
    add(section,node("summary","","当前版本的冻结参考图（只读）"),
        node("p","muted",current.run_id+" · 预览时核对文件 SHA-256"));
    section.append(current.items.length?referenceGrid(current.items,current.run_id):node("p","muted","此版本未冻结参考图片。"));
    container.append(section);
  }
  const next=node("details");next.dataset.scope="next";next.open=saved.next??(!current&&$("#referenceIntake").hidden);
  add(next,node("summary","","项目待用参考图（新建版本时冻结）"),referenceGrid(state.refs.items,null));
  const note=state.refs.route==="recolor"?
    "局部改色无需图片。按图上色使用已配准的 RGBA PNG（每边最多 2048 像素），可选 1–6 个方向。创建版本后，在「配置颜色」中设置投影框与耗材槽。":
    "必填项来自项目当前制作流程的图片绑定，不影响已创建的版本。";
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
  const mfg=analysis.manufacturability||{};
  const profile=(stageConfig("plan")&&stageConfig("plan").policy&&stageConfig("plan").policy.manufacturability)||{};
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
  if(Array.isArray(mfg.dimensions_mm)&&mfg.dimensions_mm.length===3){
    const item=node("div","metric");
    add(item,node("small","","尺寸 (mm)"),node("strong","",mfg.dimensions_mm.map(x=>Number(x).toFixed(1)).join(" × ")));
    grid.append(item);
  }
  if(mfg.min_opposing_surface_mm!==null&&mfg.min_opposing_surface_mm!==undefined){
    const limit=profile.min_wall_mm;
    const ok=limit===undefined||Number(mfg.min_opposing_surface_mm)>=Number(limit);
    const item=node("div","metric"+(ok?"":" fail"));
    add(item,node("small","","壁厚采样最小 (mm)"+(limit!==undefined?(" · 要求 ≥"+limit):"")),
        node("strong","",Number(mfg.min_opposing_surface_mm).toFixed(3)));
    grid.append(item);
  }
  if(mfg.overhang_area_ratio!==null&&mfg.overhang_area_ratio!==undefined){
    const limit=profile.max_downward_area_ratio;
    const ok=limit===undefined||Number(mfg.overhang_area_ratio)<=Number(limit);
    const item=node("div","metric"+(ok?"":" fail"));
    add(item,node("small","","向下悬垂面积比"+(limit!==undefined?(" · 要求 ≤"+limit):"")),
        node("strong","",Number(mfg.overhang_area_ratio).toFixed(4)));
    grid.append(item);
  }
  container.append(grid);
  if(grid.querySelector(".metric.fail")){
    container.append(node("div","hint warning","上面标红的制造筛查指标未达到当前 Profile 要求，因此制造方案会停在人工处理。"));
  }
}
function renderPlan(container,plan){
  container.append(node("div","divider"),node("div","subheading","制造方案"));
  const decision=node("div","hint"+(plan.decision==="manual_required"?" warning":""),
    "处理建议："+({manual_required:"需要人工处理",no_change:"无需修改",auto:"自动处理",automatic:"自动处理"}[plan.decision]||plan.decision||plan.unavailable||"未确定")+
    (plan.reason?" · "+plan.reason:""));
  container.append(decision);
  if(plan.blockers?.length){
    container.append(node("div","subheading","阻断原因"));
    const ul=node("ul","issue-list");
    plan.blockers.forEach(x=>ul.append(node("li","",x)));
    container.append(ul);
  }
  if(plan.operations?.length)container.append(node("p","muted","拟执行操作："+plan.operations.join("、")));
  const mfg=(state.session?.progress?.analysis||{}).manufacturability||null;
  const profile=(stageConfig("plan")&&stageConfig("plan").policy&&stageConfig("plan").policy.manufacturability)||null;
  if(mfg&&(mfg.min_opposing_surface_mm!==undefined||mfg.overhang_area_ratio!==undefined)){
    const lines=[];
    if(mfg.min_opposing_surface_mm!==null&&mfg.min_opposing_surface_mm!==undefined){
      lines.push("壁厚采样最小 "+Number(mfg.min_opposing_surface_mm).toFixed(3)+" mm"+
        (profile&&profile.min_wall_mm!==undefined?("（要求 ≥ "+profile.min_wall_mm+" mm）"):""));
    }
    if(mfg.overhang_area_ratio!==null&&mfg.overhang_area_ratio!==undefined){
      lines.push("向下悬垂面积比 "+Number(mfg.overhang_area_ratio).toFixed(4)+
        (profile&&profile.max_downward_area_ratio!==undefined?("（要求 ≤ "+profile.max_downward_area_ratio+"）"):""));
    }
    if(lines.length)container.append(node("div","hint warning","筛查证据："+lines.join("；")+"。"));
  }
  const next=state.session?.next||{};
  if(plan.decision==="manual_required" && next.action==="manual_manufacturing_required"){
    const progress=state.repairProgress||{attempts:0,ready:0};
    const progressBox=node("div","action-card repair-progress");
    progressBox.append(node("div","subheading","AI 修复进度"));
    progressBox.append(node("div","hint",progress.attempts
      ?"流程已自动评估 "+progress.attempts+" 个修复候选，其中 "+progress.ready+" 个通过几何分析与制造方案筛查。"
      :"尚未记录修复评估；AI 修复流程产出候选并通过 fdm repair-eval 后，评估进度与结果会显示在这里。"));
    if(progress.latest){
      const l=progress.latest;
      const detail=[];
      if(l.wall_min_mm!==null&&l.wall_min_mm!==undefined)detail.push("壁厚采样最小 "+Number(l.wall_min_mm).toFixed(3)+" mm");
      if(l.overhang_ratio!==null&&l.overhang_ratio!==undefined)detail.push("悬垂比 "+Number(l.overhang_ratio).toFixed(4));
      const status=l.ready?"通过":("未通过"+(l.blockers?.length?"："+l.blockers.join("、"):""));
      progressBox.append(node("div","hint"+(l.ready?"":" warning"),
        "最近评估（"+String(l.sha256||"").slice(0,12)+"…）："+status+
        (detail.length?" · "+detail.join(" · "):"")+
        (l.evaluated_at?" · "+String(l.evaluated_at).slice(5,19).replace("T"," "):"")));
    }
    if(progress.latest_ready){
      const r=progress.latest_ready;
      progressBox.append(node("div","hint","最近通过筛查的候选："+
        (r.wall_min_mm!==null&&r.wall_min_mm!==undefined?"壁厚采样最小 "+Number(r.wall_min_mm).toFixed(3)+" mm · ":"")+
        (r.overhang_ratio!==null&&r.overhang_ratio!==undefined?"悬垂比 "+Number(r.overhang_ratio).toFixed(4)+" · ":"")+
        "SHA-256 "+String(r.sha256||"").slice(0,12)+"…"));
    }
    container.append(progressBox);
    const source=state.repairedSource||{};
    const where=source.path||"assets/repaired/source.glb";
    if(source.matches_source===true){
      container.append(node("div","hint warning","当前版本的源模型已经是检测到的修复模型 "+where+"。等待流程产出新的修复候选（评估通过后自动写入 assets/repaired/source.glb）；页面会自动识别并在此请求你确认是否加载。"));
    }else if(source.available){
      const box=node("div","action-card repair-candidate");
      box.append(node("div","subheading","检测到修复候选模型"));
      box.append(node("div","hint warning","流程已自动识别项目内的修复 GLB："+where+
        (source.sha256?"（SHA-256 "+String(source.sha256).slice(0,12)+"…）":"")+
        "。确认加载将在当前版本内原地迭代：归档当前源模型、分析与制造方案，替换源模型并自动重新运行 几何分析与制造方案，不新建版本。请查看预览后确认是否加载。"));
      renderRepairCandidatePreview(box,source);
      const btn=node("button","button primary","确认加载修复模型到当前版本");
      btn.type="button";btn.disabled=!!runningJob();
      btn.onclick=()=>confirmLoadRepair(source);
      box.append(btn);container.append(box);
    }else{
      container.append(node("div","hint","尚未检测到修复候选 GLB。AI 修复流程评估通过后会把候选写入 assets/repaired/source.glb（fdm repair-eval --promote）；页面自动识别后只需要你确认是否加载，无需选择文件。"));
    }
  }
  if(plan.decision==="no_change"){
    const source=state.repairedSource||{};
    if(source.available && source.matches_source===false){
      const where=source.path||"assets/repaired/source.glb";
      renderSourceCandidateCard(container, source, "检测到新的源模型修正候选",
        "流程已在项目内生成新的源模型候选："+where+
        (source.sha256?"（SHA-256 "+String(source.sha256).slice(0,12)+"…）":"")+
        "，当前版本的源模型与它不同。确认加载将在当前版本内原地迭代：归档当前源模型及全部下游阶段到 repair-history，替换源模型并自动重新运行 几何分析与制造方案 及后续自动阶段，不新建版本。请查看 3D 预览后确认是否加载。");
    }
  }
  if(next.action==="review_repaired_run" && next.repair_run){
    container.append(node("div","hint warning","修复后的模型在版本 "+next.repair_run+"。当前运行仍保留原来的制造方案。打开该版本后确认源模型；此页面不会批准。"));
    const open=node("button","button","打开修复运行");
    open.type="button";
    open.style.marginTop="10px";
    open.onclick=()=>selectExistingRun(next.repair_run);
    container.append(open);
  }
}
function renderSourceCandidateCard(container,source,title,message){
  const box=node("div","action-card repair-candidate");
  box.append(node("div","subheading",title||"检测到源模型修正候选"));
  box.append(node("div","hint warning",message));
  renderRepairCandidatePreview(box,source);
  const btn=node("button","button primary","确认加载修复模型到当前版本");
  btn.type="button";btn.disabled=!!runningJob();
  btn.onclick=()=>confirmLoadRepair(source);
  box.append(btn);container.append(box);
}
function renderGenerateSourceCandidate(container,progress){
  const source=state.repairedSource||{};
  if(!source.available||source.matches_source!==false)return;
  const box=node("div","action-card");
  box.append(node("div","subheading","检测到新的源模型修正候选"));
  box.append(node("div","hint warning","AI 已在项目内准备新的源模型候选 "+
    (source.path||"assets/repaired/source.glb")+
    "，与当前版本的 source.glb 不同。请前往「制造方案」阶段查看 3D 预览并确认是否替换当前版本源模型（原地迭代，不新建版本）。"));
  const btn=node("button","button primary","前往制造方案查看候选");
  btn.type="button";
  btn.onclick=()=>{showStep("plan");};
  box.append(btn);container.append(box);
}
function renderRepairCandidatePreview(container,source){
  const sha=source.sha256||"";
  const label=source.path||"assets/repaired/source.glb";
  const url="/api/repair-model?"+params({project:state.project,run:state.session.active_run,v:sha});
  const models=[{url,label,color:"#7fb2d4"}];
  const key=JSON.stringify(["repair",url,sha]);
  const fallback=reason=>fallbackForArtifacts([{
    path:label,label,
    urlBuilder:view=>"/api/repair-preview?"+params({project:state.project,run:state.session.active_run,view,v:sha})
  }],reason);
  const section=node("div","preview-section");
  section.append(node("div","subheading","修复候选 3D 预览"));
  section.append(acquireViewer(key,{
    placeholder:"正在准备修复候选 3D 预览（"+(source.bytes?size(source.bytes):"GLB")+"）…",
    prepare:()=>({models,fallback,downloadName:"repair-candidate.png"}),
    fallback
  }));
  section.append(node("div","hint","由浏览器内本地 WebGL 渲染当前修复候选；可旋转/缩放核对造型与分色。确认后仅替换当前版本的源模型并自动重跑 几何分析与制造方案。"));
  container.append(section);
}
async function confirmLoadRepair(source){
  if(!state.project||state.busy||runningJob())return;
  const run=state.session?.active_run;
  if(!run||source!==state.repairedSource||!source.sha256||!source.base_sha256){
    toast("候选状态已变化，请刷新后重新预览。",true);return;
  }
  if(!window.confirm("确认加载修复候选 "+(source.path||"")+" 到当前版本并批准该模型？将归档原模型和下游产物，自动继续几何分析与制造方案，不新建版本。"))return;
  state.busy=true;
  try{
    const result=await api("/api/repair-source?"+params({project:state.project,run}),{
      method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({source_sha256:source.sha256,base_sha256:source.base_sha256})});
    toast("已确认加载修复模型（第 "+(result.attempt||"?")+" 次迭代），正在自动重新分析…");
    await refreshSession().catch(()=>{});
    if(result.job){
      state.execution=null;state.job=result.job;
      if(state.session?.progress)renderDetails(state.session.progress);
      watchJob(result.job.id,result.job);
    }
  }catch(e){toast("加载修复模型失败："+e.message,true);}
  finally{state.busy=false;}
}
async function selectExistingRun(runId){
  if(!state.project||!runId||state.busy)return;
  state.busy=true;
  try{
    await api("/api/select-run",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({project:state.project,run:runId})});
    resetSelection();
    await refreshSession();
  }catch(e){toast("切换版本失败："+e.message,true);}
  finally{state.busy=false;}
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
  if(!run){logs.append(node("p","muted","创建版本后将显示最近执行事件。"));return;}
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
async function loadDesigns(){
  const project=state.project,run=state.session?.active_run||"";
  const panel=$("#designHistory"),list=clear($("#designList")),save=$("#saveDesign");
  panel.dataset.run=run;
  const key=++designLoad;
  save.disabled=true;
  try{
    const data=await api("/api/versions?"+params({project,run}));
    if(key!==designLoad||state.project!==project||run!==(state.session?.active_run||""))return;
    save.disabled=!run||!data.base_sha256;
    save.onclick=()=>updateDesign("save",{project,run,base_sha256:data.base_sha256});
    $("#selectedDesign").textContent=data.selected_version?"已选 "+data.selected_version.slice(0,12):"尚未选择";
    if(!data.versions.length)list.append(node("p","","还没有保存的设计快照。"));
    for(const row of data.versions.sort((a,b)=>(b.run_updated_at||"").localeCompare(a.run_updated_at||""))){
      const id=row.version,short=id.slice(0,12),selected=id===data.selected_version;
      const line=node("div","design-row");
      line.title=id;
      list.append(line);
      if(row.error){line.append(node("span","",short+" · 快照清单损坏"));continue;}
      const label=(selected?"已选 · ":"")+short+" · "+new Date(row.run_updated_at).toLocaleString("zh-CN")+" · "+row.stages.length+" 个已完成步骤";
      const restore=node("button","button",selected?"校验并查看位置":"恢复快照");
      restore.onclick=()=>updateDesign("restore",{project,version:id,revision:data.revision});
      add(line,node("span","",label),restore);
      if(row.route==="recolor"&&row.stages.includes("source")){
        const fork=node("button","button","从快照重新配色");
        fork.onclick=()=>forkRecolor(id);
        line.append(fork);
      }
    }
  }catch(e){if(key===designLoad&&state.project===project)toast("读取快照失败："+e.message,true);}
}
let designLoad=0;
async function updateDesign(action,payload){
  if(state.busy||state.project!==payload.project)return;
  if(action==="save"&&payload.run!==state.session?.active_run)return;
  if(action==="restore"&&!window.confirm("选择快照 "+payload.version.slice(0,12)+"？工作版本保持不变。"))return;
  state.busy=true;
  const info=$("#designResult");
  info.textContent="正在校验文件…";
  try{
    const result=await api("/api/version-"+action,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
    info.textContent=result.path?"已校验，快照目录为 "+result.path:"已保存快照 "+result.version.slice(0,12);
    await refreshSession().catch(()=>toast("请刷新查看最新选择。",true));
  }catch(e){info.textContent="快照操作未完成："+e.message;}
  finally{state.busy=false;await loadDesigns();}
}
$("#designHistory").ontoggle=()=>{if($("#designHistory").open)loadDesigns();};
$("#reloadDesigns").onclick=loadDesigns;

async function forkRecolor(version=null,painted=false){
  const project=state.project,run=state.session?.active_run;
  if(!project||(!version&&!run)||state.busy)return;
  const key=JSON.stringify([painted?"fdm.painted":"fdm.recolor",state.directoryKey,project,version||run]);
  const post=(path,data)=>api(path,{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify(data)});
  state.busy=true;
  try{
    const pending=sessionStorage.getItem(key);
    let payload;
    if(pending){
      if(!window.confirm("重试上次配色版本创建？已创建的版本会直接返回。"))return;
      payload=JSON.parse(pending);
    }else if(version){
      if(!window.confirm("沿用快照 "+version.slice(0,12)+" 的原始工程和参考图？新工作版本需要重新确认、配色与切片。"))return;
      payload={project,version,request_id:newRequestId()};
      sessionStorage.setItem(key,JSON.stringify(payload));
    }else{
      const impact=await post("/api/recolor-impact",{project,run});
      if(state.project!==project||state.session?.active_run!==run)return;
      if(!window.confirm(painted?"以已上色的结果新建版本？请重新确认工程、配置颜色并切片验收。":"沿用此版本的原始 3MF 和冻结参考图？新版本需重新确认源工程、配置颜色并切片验收。原版本保持不变。"))return;
      payload={project,run,painted,base_sha256:impact.base_sha256,request_id:newRequestId()};
      sessionStorage.setItem(key,JSON.stringify(payload));
    }
    const result=await post(version?"/api/version-fork":"/api/fork-recolor",payload);
    sessionStorage.removeItem(key);
    if(state.project===project){
      resetSelection();
      await refreshSession().catch(()=>toast("请刷新查看配色版本 "+result.run_id,true));
    }
    toast("配色版本已创建："+result.run_id);
  }catch(e){
    if(e.status===400)sessionStorage.removeItem(key);
    toast("重新配色未完成："+e.message,true);
  }finally{state.busy=false;}
}
async function createRun({start=true,expectedMode,prompt}={}){
  if(!state.project||state.busy)return;
  const key="fdm.create:"+state.directoryKey+":"+state.project;
  const pending=sessionStorage.getItem(key);
  if(!window.confirm(pending?"确认重试上次创建？已提交的版本将直接返回，不会重复创建。":
    (prompt||"确认创建新的版本？将快照当前参考图片与制作流程，历史运行不变。")))return;
  state.busy=true;$("#newRunButton").disabled=true;
  try{
    const requestId=pending||newRequestId();
    sessionStorage.setItem(key,requestId);
    const result=await api("/api/new-run",{method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({project:state.project,request_id:requestId,start,expected_reference_mode:expectedMode})});
    sessionStorage.removeItem(key);
    toast(result.job?"已确认版本并开始自动执行："+result.run_id:"已确认版本："+result.run_id+(result.warning?"（请刷新查看）":""));
    await refreshProjects().catch(()=>{});
    await refreshSession().catch(()=>toast("版本已创建，但页面未刷新："+result.run_id,true));
    if(result.job&&state.session?.progress){
      state.execution=null;state.job=result.job;
      renderDetails(state.session.progress);
      watchJob(result.job.id,result.job);
    }
    if(!start&&!nativeRecolor()&&state.session?.active_run===result.run_id)$("#stageDetails").scrollIntoView({block:"start"});
  }catch(e){
    if(e.status===400)sessionStorage.removeItem(key);
    toast((e.status===400||e.status===409?"未能创建版本：":"创建结果未确认，可重试上次请求：")+e.message,true);
  }
  finally{state.busy=false;$("#newRunButton").disabled=false;}
}
async function changeRun(event){
  if(!event.target.value)return;
  await selectExistingRun(event.target.value);
}
$("#refreshButton").onclick=async()=>{try{await refreshProjects();await refreshSession();toast("已刷新");}catch(e){toast(e.message,true);}};
$("#forkRecolor").onclick=()=>forkRecolor();
$("#newRunButton").onclick=()=>createRun({start:!nativeRecolor()});
$("#runSelect").onchange=changeRun;
$("#closeDialog").onclick=()=>$("#documentDialog").close();
document.addEventListener("DOMContentLoaded",()=>{
  bindTaskEmphasis();
  bindWorkflow();
  init();
  setInterval(async()=>{
    if(state.busy||state.refreshing||!state.project||!state.token||document.hidden)return;
    const active=document.activeElement;
    if(document.querySelector('dialog[open]'))return;
    // Source and color forms survive unchanged session polls; keep observing
    // the run while the user is choosing a file or editing a color mapping.
    if(!$("#stageDetails").dataset.formKey&&((active?.closest("#stageDetails")&&["INPUT","TEXTAREA","SELECT"].includes(active.tagName))||
      document.querySelector('#stageDetails input[type="file"].has-file')))return;
    state.refreshing=true;
    try{await refreshSession();if(++state.refreshNumber%5===0)await refreshProjects();}
    catch(e){$("#lastUpdated").textContent="更新失败"; }
    finally{state.refreshing=false;}
  },7000);
});

async function renderRegionReview(container,artifact){
  const section=node("div","preview-section");
  container.append(section);
  const project=state.project,run=state.session.active_run;
  const key="review:"+artifact.sha256;
  try{
    const plan=state.drafts[key]||await api("/api/artifact?"+params({project,run,path:artifact.path}));
    if(!section.isConnected)return;
    state.drafts[key]=plan;
    if(plan.schema==="fdm.recolor.views.v1"){
      section.append(node("h3","","按图上色方案"),node("p","","参考图："+(plan.views||[]).map(v=>SIDES[v.direction]||v.direction).join("、")));
      for(const [slot,color] of Object.entries(plan.palette||{}))section.append(node("p","paint-mapping","参考色 "+color+" → 耗材槽 "+slot));
      section.append(node("p","muted",plan.unresolved_slot?"无法判断的面使用槽 "+plan.unresolved_slot+"。":"遇到无法判断的面会停止，请核对参考图覆盖范围。"));
      return;
    }
    if(plan.schema!=="fdm.recolor.regions.v1"){
      section.append(node("p","hint warning","无法预览这种配色方案，请核对本步方案文件。"));return;
    }
    const url="/api/region-review?"+params({project,run,source:plan.source_sha256,plan:artifact.sha256});
    section.append(node("h3","","局部改色预览"));
    for(const r of plan.regions)section.append(node("p","",r.name+" · "+r.faces.length+" 面 → 槽 "+r.slot));
    section.append(acquireViewer(url,{prepare:()=>({models:[{url,label:"改色方案"}]})}));
  }catch(e){section.append(node("p","hint warning",e.message));}
}

const cadLabels={bore_a:"A端内径",bore_b:"B端内径",depth_a:"A端插深",depth_b:"B端插深",
  transition:"过渡高度",wall:"壁厚",outer_a:"A端外径",outer_b:"B端外径",height:"总高"};
function cadSummary(spec){
  return Object.entries(spec.parameters).map(([key,x])=>cadLabels[key]+" "+x+" mm").join("，");
}
function renderCad(){
  const input=$("#cadText"),result=$("#cadResult"),create=$("#cadCreate"),review=$("#cadPreview");
  const project=state.project,run=state.session.active_run;
  const current=state.session.cad,draft=state.drafts.cadForm||(state.drafts.cadForm={});
  const request=state.dialogue.messages.filter(m=>m.role==="user"&&(m.binding?.run_id||null)===(run||null)).at(-1);
  const post=(url,body)=>api(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({project,...body})});
  $("#cadCurrent").textContent=current?"当前版本 · "+cadSummary(current):
    "示例 · A端内径80mm，B端内径60mm，A端插深20mm，B端插深15mm，过渡高度30mm，壁厚2mm";
  input.placeholder=current?"例如 把B端内径改为65mm。其余参数沿用当前版本。":"请填写上述六项尺寸，每项注明 mm";
  if(draft.text===undefined)draft.text=current?"":state.dialogue.brief;
  input.value=draft.text;
  const sync=()=>{
    result.textContent=draft.result||"";
    create.hidden=!draft.spec;
    create.disabled=review.disabled=!!draft.busy||!!runningJob();
  };
  input.oninput=()=>{draft.text=input.value;draft.spec=null;draft.result="";sync();};
  $("#cadMessage").disabled=!request;
  $("#cadMessage").onclick=()=>{input.value=request.text;input.oninput();};
  review.onclick=async()=>{
    const text=input.value;
    draft.busy=true;draft.spec=null;sync();
    try{
      const data=await post("/api/cad-preview",{text,run});
      if(input.value!==text)return;
      draft.result=cadSummary(data.cad)+"。变更项："+data.cad.changed.map(k=>cadLabels[k]).join("、");
      if(data.available){draft.spec=data.cad;draft.id=newRequestId();}
      else draft.result+='。请先安装 pip install "fdm-workbench[cad]"';
    }catch(e){draft.result=e.message;}
    finally{draft.busy=false;if(state.drafts.cadForm===draft)sync();}
  };
  create.onclick=async()=>{
    if(!draft.spec||state.busy||draft.busy)return;
    state.busy=draft.busy=true;sync();
    try{
      await post("/api/cad-create",{cad:draft.spec,request_id:draft.id});
      if(state.project===project)await refreshSession();
      toast("参数已冻结，点击「继续执行」生成实体并复测尺寸。");
    }catch(e){draft.result=e.message;}
    finally{state.busy=draft.busy=false;if(state.drafts.cadForm===draft)sync();}
  };
  sync();
}
async function renderDimensions(container,artifact){
  const box=node("div","action-card");
  container.append(box);
  try{
    const key="dimensions:"+artifact.sha256;
    const data=state.drafts[key]||await api("/api/artifact?"+params({project:state.project,run:state.session.active_run,path:artifact.path}));
    if(!box.isConnected)return;
    state.drafts[key]=data;
    const table=node("table","cad-table"),head=node("tr");
    for(const text of ["尺寸 (mm)","目标","STEP","STL 顶点"])head.append(node("th","",text));
    table.append(head);
    for(const [k,label] of Object.entries(cadLabels)){
      const row=node("tr");
      row.append(node("th","",label));
      for(const values of [data.expected,data.measurements.step.measured,data.measurements.stl.measured])
        row.append(node("td","",values[k].toFixed(4)));
      table.append(row);
    }
    add(box,table,node("p","hint","STL 采用顶点测量，不包含弦高误差和打印收缩。"));
    renderArtifact(box,artifact);
  }catch(e){box.append(node("p","hint warning",e.message));}
}

const engineNames={visual:"复测候选",extrude:"正面拉伸",hull:"轮廓求交",run:"版本模型",external:"外部模型",smooth:"顶部平滑"};
let library=null;
function setupCandidates(){
  const panel=$("#candidatePanel");
  const enabled=state.refs.route==="reconstruction"&&!state.dialogue?.text_kind;
  panel.classList.toggle("is-hidden",!enabled);
  if(library?.project===state.project&&enabled)return;
  library?.dispose();
  library=null;
  panel.open=false;
  if(!enabled)return;
  const project=state.project,engine=$("#draftEngine"),status=$("#draftStatus");
  const list=clear($("#draftList")),compare=clear($("#draftCompare")),views=clear($("#draftViews"));
  const build=$("#buildDraft"),reload=$("#reloadDrafts");
  let items=[],chosen=[],controllers=[],generation=0,busy=false;
  const dispose=()=>{generation++;controllers.forEach(c=>c.dispose());controllers=[];clear(compare);};
  const self=library={project,dispose,compareMount(parent,id){
    if(library!==self||busy)return;
    chosen=[parent,id];
    if(panel.open)action(()=>load(chosen));else panel.open=true;
    panel.scrollIntoView({block:"start"});
  }};
  const post=(url,body)=>api(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({project,...body})});
  const file=(id,name)=>"/api/candidate-file?"+params({project,id,file:name});
  const label=c=>engineNames[c.origin.engine]+" · "+c.id.slice(0,8);
  const controls=["front","left","back","right"].map(v=>{
    const box=node("input");box.type="checkbox";box.value=v;box.checked=v==="front";
    views.append(add(node("label"),box,node("span","",SIDES[v])));
    return box;
  });
  function update(){
    $("#draftDepthLabel").hidden=!(["extrude","visual"].includes(engine.value));
    $("#draftThreshold").hidden=engine.value!=="visual";
    if(engine.value==="visual"&&!controls[1].checked&&!controls[3].checked)controls[1].checked=true;
    build.textContent=engine.value==="visual"?"预览重建计划":engine.value==="run"?"收录当前版本":"生成候选";
  }
  engine.value="extrude";engine.onchange=update;update();
  async function action(task){
    if(busy||state.busy||runningJob())return;
    busy=build.disabled=reload.disabled=true;
    status.textContent="正在处理候选…";
    try{
      await task();
    }catch(e){if(library===self)status.textContent=e.message;}
    finally{busy=false;if(library===self)build.disabled=reload.disabled=false;}
  }
  async function load(pair){
    const data=await api("/api/candidates?"+params({project}));
    if(library!==self||!panel.open)return;
    items=data.items.filter(c=>!c.invalid);
    chosen=(pair||chosen).filter(id=>items.some(c=>c.id===id));
    status.textContent=items.length+" 个候选，可同时比较两个。"+
      (items.length===data.items.length?"":"存在损坏的候选记录。");
    render();
  }
  async function generate(body){
    const c=await post("/api/candidate-create",body);
    if(library!==self)return;
    await load([...new Set([body.parent||chosen.at(-1),c.id])].filter(Boolean));
  }
  function render(){
    dispose();clear(list);
    const epoch=generation;
    for(const c of items){
      const button=node("button","button"+(chosen.includes(c.id)?" primary":""),label(c));
      button.setAttribute("aria-pressed",String(chosen.includes(c.id)));
      button.onclick=()=>{
        chosen=chosen.includes(c.id)?chosen.filter(id=>id!==c.id):[...chosen.slice(-1),c.id];
        render();
      };
      list.append(button);
    }
    const pair=chosen.map(id=>items.find(c=>c.id===id));
    if(pair.length===2&&!sameProjection(pair[0],pair[1]))
      status.textContent="两个候选的参考图或投影方式不同，请勿直接比较分数。";
    else if(pair.length)status.textContent="已选 "+pair.length+" 个候选，采用前请核对外观。";
    for(const c of pair){
      const card=node("article","action-card"),host=node("div","viewer-host");
      const url=file(c.id,"source.glb");
      add(card,node("h3","",label(c)),node("small","",c.quality.triangles+" 面 · "+
        (c.origin.base?"装配前外形投影":c.registered?"按原画幅投影":"居中按最长轴缩放")),host);
      if(c.origin.trace)card.append(node("p","hint",steps(c.origin.trace)));
      if(c.origin.base)card.append(node("p","","双孔底座 · 孔距 "+c.origin.base.pitch_mm+" mm · 孔径 "+c.origin.base.diameter_mm+" mm"));
      if(c.origin.base){
        const base=c.origin.base;
        card.append(node("p","hint","连接体积 "+base.joint_mm3.toFixed(2)+" mm³"+
          (base.appearance_clearance_mm!=null?" · 孔至外形投影 "+base.appearance_clearance_mm+" mm · X 向边距 "+base.edge_clearance_mm+" mm":"")));
        const from=c.origin.plan?.revision;
        if(from)card.append(node("p","hint","基于 "+from.parent.slice(0,8)+" · 复核 "+from.protected+" 个保护面"));
      }
      if(c.origin.paint){
        const paint=c.origin.paint;
        card.append(node("p","","外观配色 · 未投影 "+paint.unmapped+" 面采用首色。请核对实物耗材映射。"));
        if(paint.missing_views?.length)card.append(node("p","hint","缺少视图 "+paint.missing_views.map(v=>SIDES[v]).join("、")));
        for(const [view,r] of Object.entries(paint.views||{})){
          card.append(node("p","hint",SIDES[view]+" · 偏色或缺失 "+r.mismatch_pixels+"/"+r.reference_pixels+" 像素，遮挡 "+r.occluded_faces+" 面"+
            (r.mismatch_box?"，偏差框 "+r.mismatch_box.join(", "):"")));
          for(const area of r.regions||[])card.append(node("p","hint",area.name+" · 色号 "+area.slot+" 覆盖 "+area.matched+"/"+area.total));
        }
      }
      for(const r of c.origin.region_results||[])card.append(node("p","hint",SIDES[r.view]+" "+r.name+" · 重涂后覆盖 "+r.matched+"/"+r.total));
      if(c.origin.color_parent)card.append(node("p","",c.origin.summary));
      if(c.origin.parent)card.append(node("p","hint","基于 "+c.origin.parent.slice(0,8)+" 平滑顶部 "+c.origin.top_percent+
        "%，移动 "+c.origin.moved_vertices+" 个顶点，保护 "+c.origin.protected_triangles+" 个三角面。"));
      if(c.origin.depth)card.append(node("p","hint","拉伸厚度为画幅的 "+Math.round(c.origin.depth*100)+"%"));
      const scores=node("div","draft-scores");
      for(const [v,score] of Object.entries(c.quality.views)){
        const img=node("img");img.src=file(c.id,v+".png");img.alt=SIDES[v]+"轮廓差异";
        scores.append(add(node("div"),img,node("small","",SIDES[v]+" "+(100*score.iou).toFixed(1)+"%")));
      }
      card.append(scores);
      if(c.registered&&!c.origin.palette){
        const top=node("input");top.type="number";top.min=5;top.max=75;top.value=25;
        const edit=node("button","button","平滑并另存");
        edit.onclick=()=>action(()=>generate({engine:"smooth",parent:c.id,top:Number(top.value)}));
        card.append(add(node("div","candidate-tools"),add(node("label"),node("span","","顶部 "),top,node("span",""," %")),edit));
      }
      const select=node("button","button primary","采用此候选");
      select.onclick=()=>action(async()=>{
        if(!window.confirm("使用该候选及其冻结参考图新建标准模型优化版本？将停在 GLB 人工审核，原版本保留。")){
          status.textContent="已取消采用";return;
        }
        const key=JSON.stringify(["fdm.candidate",state.directoryKey,project,c.id]);
        const request_id=sessionStorage.getItem(key)||newRequestId();
        sessionStorage.setItem(key,request_id);
        await post("/api/candidate-select",{id:c.id,request_id});
        sessionStorage.removeItem(key);
        if(library!==self)return;
        panel.open=false;
        await refreshSession();
        toast("已创建新版本，等待人工审核模型。");
      });
      card.append(select);compare.append(card);
      ensureViewerLib().then(()=>{
        if(epoch===generation&&library===self)
          controllers.push(window.FdmViewer.mount(host,{models:[{url,label:label(c)}]}));
      }).catch(e=>{host.textContent=e.message;});
    }
  }
  panel.ontoggle=()=>{if(panel.open)action(()=>load());else dispose();};
  reload.onclick=()=>action(()=>load());
  function steps(trace){
    return trace.map(row=>engineNames[row.engine]+" · "+Object.entries(row.views).map(([v,s])=>SIDES[v]+" "+(100*s.iou).toFixed(1)+"%").join(" / ")).join(" → ");
  }
  async function review(plan){
    if(library!==self)return;
    if(plan.schema!=="fdm.visual.v1"||plan.context_id!==state.dialogue.context_id)throw new Error("请先刷新并重新规划。");
    const g=plan.goal;
    const regions=(g.regions||[]).map(r=>SIDES[r.view]+"「"+r.name+"」范围 "+r.box.join(", ")+"，色号 "+r.slot+" 覆盖至少 "+(100*r.minimum)+"%");
    const extra=g.palette?["外观色板 "+g.palette.join("、"),...regions].join("\n"):g.base?"底座（毫米） "+JSON.stringify(g.base):"仅生成几何";
    if(!window.confirm([g.views.map(v=>SIDES[v]).join("、")+" · 厚度 "+(g.depth*100).toFixed(1)+"%",
        "每个方向最低轮廓重合率 "+(100*g.min_iou).toFixed(1)+"%，未通过则按多视图重建一次。",
        extra,"只生成待选候选，保留当前版本。确认执行？"].join("\n"))){status.textContent="已取消";return;}
    const result=await post("/api/design-execute",{plan,confirmed:true});
    if(library!==self)return;
    if(result.status==="blocked"){
      const last=result.trace.at(-1);
      const issues=last.paint?.failed_regions?.map(r=>SIDES[r.view]+"「"+r.name+"」"+
        (r.total?"色号 "+r.slot+" 覆盖不足（"+r.matched+"/"+r.total+"）":"参考图中没有色号 "+r.slot+"，请核对选区和色板"));
      status.textContent=steps(result.trace)+"。"+(last.mount_failure||issues?.join("、")||"仍未通过，请核对视图方向、缩放和对齐。");
      return;
    }
    await load([result.id]);
  }
  $("#draftExternal").onclick=()=>action(async()=>review(await api("/api/design-external?"+params({project}))));
  build.onclick=()=>action(async()=>{
    const views=controls.filter(x=>x.checked).map(x=>x.value),depth=Number($("#draftDepth").value)/100;
    if(engine.value==="visual"){
      const plan=await post("/api/design-plan",{params:{views,depth,min_iou:Number($("#draftIoU").value)/100}});
      return review(plan);
    }
    return generate({engine:engine.value,run:state.session.active_run,views,depth});
  });
  build.disabled=reload.disabled=false;
}
function sameProjection(a,b){
  return a.quality.projection===b.quality.projection&&a.views.length===b.views.length&&
    a.views.every(v=>b.views.includes(v)&&a.files["inputs/original/"+v+".png"]===b.files["inputs/original/"+v+".png"]);
}

function setupAssembly(){
  const panel=$("#assemblyPanel"),project=state.project,run=state.session.active_run;
  const ready=id=>state.session.progress?.stages.some(r=>r.id===id&&["done","approved"].includes(r.status));
  const visible=run&&state.route==="reconstruction"&&ready("generate");
  panel.classList.toggle("is-hidden",!visible);
  const stage=$("#assemblyStage"),size=$("#assemblySize"),status=$("#assemblyStatus"),editor=$("#assemblyEditor");
  const text=$("#assemblyPlan"),joint=$("#assemblyJoint"),inspect=$("#assemblyInspect"),create=$("#assemblyCreate");
  const digest=id=>state.session.progress?.stages.find(r=>r.id===id)?.artifacts?.find(a=>a.path.endsWith(".glb"))?.sha256;
  stage.options[1].disabled=!ready("verify");
  const key=JSON.stringify([project,run,!!visible,digest("generate")]);
  const invalid=stage.value==="manufacture"&&(stage.options[1].disabled||stage.dataset.digest!==(digest("manufacture")||""));
  if(panel.dataset.key===key&&!invalid)return;
  panel.dataset.key=key;
  panel.open=false;
  stage.value="generate";size.value=100;
  function reset(){
    stage.dataset.digest=digest(stage.value)||"";
    editor.classList.add("is-hidden");status.textContent="";text.value="";
  }
  const generation=Symbol();
  panel.assemblyGeneration=generation;
  reset();stage.onchange=size.oninput=reset;
  const post=(url,data)=>api(url,{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({project,run,stage:stage.value,...data})});
  function busy(flag){inspect.disabled=create.disabled=stage.disabled=size.disabled=flag;}
  busy(false);
  inspect.onclick=async()=>{
    reset();busy(true);status.textContent="正在检查闭合壳体…";
    try{
      const data=await post("/api/assembly-inspect",{size_mm:Number(size.value)});
      if(panel.assemblyGeneration!==generation)return;
      status.textContent=data.shells.map(s=>"壳体 "+s.index+" 范围 "+s.bounds_mm.map(v=>v.join(", ")).join(" 至 ")).join(" · ");
      text.value=JSON.stringify(data.plan,null,2);
      joint.hidden=data.plan.mode!=="plane";
      editor.classList.remove("is-hidden");
    }catch(e){if(panel.assemblyGeneration===generation)status.textContent=e.message;}
    finally{if(panel.assemblyGeneration===generation)busy(false);}
  };
  joint.onclick=()=>{
    try{
      const plan=JSON.parse(text.value);
      plan.joint={x:0,y:0,radius:3,length:6,radial_gap:0.25,end_gap:0.4,wall:1.6};
      text.value=JSON.stringify(plan,null,2);
    }catch(e){status.textContent=e.message;}
  };
  create.onclick=async()=>{
    busy(true);
    try{
      const plan=JSON.parse(text.value);
      const id=JSON.stringify(["fdm.assembly",state.directoryKey,key,stage.value,plan]);
      const request_id=sessionStorage.getItem(id)||newRequestId();
      sessionStorage.setItem(id,request_id);
      await post("/api/assembly-create",{plan,request_id});
      sessionStorage.removeItem(id);
      if(panel.assemblyGeneration!==generation)return;
      await refreshSession();
      toast("已冻结方案，点击「继续执行」生成零件并检查装配。");
    }catch(e){if(panel.assemblyGeneration===generation)status.textContent=e.message;}
    finally{if(panel.assemblyGeneration===generation)busy(false);}
  };
}

async function renderAssemblyReview(container,progress){
  const box=node("div","action-card");
  container.append(box);
  const read=path=>api("/api/artifact?"+params({project:state.project,run:state.session.active_run,path}));
  try{
    const [assembly,plan]=await Promise.all([read("split/assembly.json"),read("orient/print-plan.json")]);
    if(!box.isConnected)return;
    const j=assembly.fit.joint;
    box.append(node("h3","","装配与独立打印"),node("p","",assembly.fit.interference_check_passed?"未检出体积干涉":"请检查干涉"));
    if(j)box.append(node("p","","单边间隙下界 "+j.min_radial_gap_bound_mm.toFixed(3)+" mm · 端部间隙 "+j.measured_end_gap_mm.toFixed(3)+" mm"));
    const table=node("table","cad-table");
    for(const cells of [["部件","朝上","支撑估重 (g)","材料费 ("+plan.currency+")"],...plan.parts.map(p=>[
      p.name,p.selected,p.orientations.find(o=>o.up===p.selected).support_g.toFixed(2),p.material_cost.toFixed(2)])]){
      const row=node("tr");for(const cell of cells)row.append(node("td","",cell));table.append(row);
    }
    box.append(table,node("p","hint","几何估算，未计换料、工时和损耗。请另行切片和试装。"+
      (plan.printer.profile_verified&&plan.filament.profile_verified?"":"机型或耗材配置未经验证。")));
    const trial=node("button","button","试打记录与偏差分析");
    trial.onclick=()=>openTrial(state.project,state.session.active_run);
    box.append(trial);
    for(const a of progress.stages.find(s=>s.id==="orient").artifacts.filter(a=>a.path.endsWith(".stl")))renderArtifact(box,a);
  }catch(e){box.textContent=e.message;}
}
