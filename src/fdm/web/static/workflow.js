"use strict";

const routeNames={reconstruction:"参考图建模",recolor:"已有模型编辑",text:"文字描述建模",parametric:"参数化建模",hybrid:"混合建模"};
const versionStates={created:"未开始",not_started:"未创建版本",running:"执行中",blocked:"已暂停",
  completed:"已完成",failed:"执行失败",paused:"已暂停",unavailable:"无法读取",released:"已发布",
  awaiting_review:"待确认",validated:"已校验",pending:"等待处理",approved:"已确认"};
const legacySteps={
  "01_views":["准备视图","检查各方向参考图是否完整、姿态是否一致。"],
  "02_geometry":["生成模型","导入模型或使用已配置的建模工具，核对轮廓和比例。"],
  "03_mesh":["检查网格","检查破面、薄壁和悬空结构，按需修复。"],
  "04_palette":["分配颜色","将模型颜色对应到实际耗材。"],
  "05_parts":["拆分零件","确认需要分别打印的部件。"],
  "06_package":["制作拓竹工程","在拓竹软件中保存配置好的 3MF 工程。"],
  "07_slice":["切片","按实际打印机和耗材设置生成刀路。"],
  "08_review":["人工验收","核对切片、颜色与支撑。"]
};
const finishing=["切片验收","核对刀路、颜色和支撑",["slice","slice-audit","review","07_slice","08_review"]];
const modeling=[
  ["准备素材","检查参考图并创建版本",["01_views"]],
  ["生成模型","检查模型外观和比例",["generate","02_geometry"]],
  ["优化模型","检查结构并复核修复结果",["analyze","plan","manufacture","verify","03_mesh"]],
  ["配色与组装","分配耗材并制作拓竹工程",["parts","package","04_palette","05_parts","06_package"]],
  finishing
];
const coloring=[
  ["导入模型","准备未切片的单网格工程",["source"]],
  ["配置颜色","选择区域或对齐视图，指定耗材槽",["color-plan"]],
  ["模型上色","检查上色结果和遗漏区域",["recolor"]],
  finishing
];

// Aggregate only for display. Every action still targets a snapshot stage.
function workflowGroups(progress,route,started){
  const definitions=progress.stages.some(row=>row.id==="split")?[
    ["拆件与装配","复测间隙并检查干涉",["split"]],
    ["打印方向","逐件比较六个方向",["orient"]],
    ["设计复核","查看装配预览与材料估算",["review"]]
  ]:progress.stages.some(row=>row.id==="cad")?[
    ["生成实体","按冻结尺寸生成 STEP、STL 和预览",["cad"]],
    ["复测尺寸","分别回读实体与网格",["measure"]],
    ["设计确认","核对尺寸和配合，保存设计归档",["review"]]
  ]:route==="recolor"?coloring:modeling;
  const groups=[];
  function append(def,row){
    let group=groups.at(-1);
    if(group?.def!==def){
      group={def,name:def[0],description:def[1],rows:[]};
      groups.push(group);
    }
    if(row)group.rows.push(row);
  }
  if(route==="reconstruction"&&progress.stages.some(s=>s.id==="generate"))append(modeling[0]);
  for(const row of progress.stages){
    const def=definitions.find(d=>d[2].includes(row.id));
    append(def||[meta(row.id).name,"查看此步骤的产物和说明"],row);
  }
  const current=started?progress.current_stage:null;
  for(const [i,g] of groups.entries()){
    g.number=i+1;
    g.active=started?g.rows.some(r=>r.id===current):i===0;
    g.target=g.rows.find(r=>r.id===current)||g.rows.find(r=>!["approved","skipped","done"].includes(r.status))||g.rows.at(-1);
    g.done=started&&!g.active&&g.rows.every(r=>["approved","skipped","done"].includes(r.status));
    g.failed=g.rows.some(r=>r.status==="failed");
  }
  return groups;
}

function resetSelection(){
  state.selectedStage=null;
  state.expanded=new Set();
  state.drafts={};
}
// The engine's next stage and the screen the user needs to read are different
// immediately after painting. This decision never advances the Run.
function paintCardStage(rows,focus,selected,sliceOpened,next,jobRunning){
  if(selected)return selected;
  if(focus!=="slice"||sliceOpened||jobRunning||next?.stage!=="slice"||next.action!=="execute_pending_stage")return focus;
  const paint=rows.find(s=>s.id==="recolor"),slice=rows.find(s=>s.id==="slice");
  const recorded=path=>paint?.artifacts?.some(a=>a.path===path&&a.valid!==false);
  return slice?.status==="pending"&&paint?.status==="done"&&recorded("recolor/model.3mf")&&recorded("recolor/color-report.json")?"recolor":focus;
}
function displayedStage(){
  return guidedPaint()?paintCardStage(state.session.progress.stages,state.focus,state.selectedStage,
    state.drafts.sliceOpened,state.session.next,!!runningJob()):state.selectedStage||state.focus;
}
function renderPaintSteps(){
  const bar=$("#paintSteps"),prepare=!state.session.active_run&&state.refs.route==="recolor";
  bar.hidden=!prepare&&!guidedPaint();
  if(bar.hidden){delete bar.dataset.key;return;}
  const view=displayedStage(),rows=state.session.progress.stages;
  const items=coloring.map(([name,,ids],i)=>{
    const members=rows.filter(s=>ids.includes(s.id)),target=members.find(s=>s.id===state.focus)?.id||members[0]?.id;
    const current=ids.includes(view)||(prepare&&i===0);
    const reached=!!state.session.active_run&&members.some(s=>s.id===state.focus||["done","approved","failed","running","awaiting_review"].includes(s.status));
    const done=!!state.session.active_run&&members.length>0&&members.every(s=>["done","approved","skipped"].includes(s.status));
    return {name,target,current,reached,done};
  });
  const key=JSON.stringify([state.project,state.session.active_run,items]);
  if(bar.dataset.key===key)return;
  bar.dataset.key=key;clear(bar);
  items.forEach(({name,target,current,reached,done},i)=>{
    const b=node("button","paint-step"+(current?" current":"")+(done?" done":""));
    b.type="button";b.disabled=!reached||current;
    if(current)b.setAttribute("aria-current","step");
    b.setAttribute("aria-label",name+" · "+(current?"正在查看":done?"已完成":reached?"可查看":"待处理"));
    add(b,node("span","step-index",String(i+1)),node("span","",name));
    b.onclick=()=>showStep(target);
    bar.append(b);
  });
}
function showStep(id){
  const progress=state.session.progress;
  if(guidedPaint()&&id==="slice")state.drafts.sliceOpened=true;
  state.selectedStage=id===state.focus?null:id;
  renderPaintSteps();
  renderStages(progress);
  renderDetails(progress);
}
function renderStages(progress){
  const list=clear($("#stageList"));
  const selected=displayedStage();
  $("#follow").hidden=!state.selectedStage;
  for(const g of state.groups){
    const target=g.target?.id||"references";
    const chosen=g.rows.some(r=>r.id===selected)||(g.number===1&&selected==="references");
    const btn=node("button","stage-item"+(chosen?" selected":"")+(g.failed?" failed":g.done?" complete":""));
    const status=g.failed?"失败":g.done?"已完成":g.active?"当前":"待处理";
    const summary=add(node("span","stage-info"),node("strong","",g.name),node("small","",g.description));
    add(btn,node("span","stage-number",g.number),summary,node("span","status-text",status));
    btn.onclick=()=>showStep(!state.session.active_run&&g.number===1?"references":target);
    if(g.active)btn.setAttribute("aria-current","step");
    list.append(btn);
    if(g.rows.length>1){
      const details=node("details","substeps");
      details.open=state.expanded.has(g.number);
      details.ontoggle=()=>{
        if(details.isConnected)details.open?state.expanded.add(g.number):state.expanded.delete(g.number);
      };
      details.append(node("summary","",g.rows.length+" 项执行明细"));
      for(const row of g.rows){
        const sub=node("button",row.id===selected?"chosen":"",meta(row.id).name+" · "+statusView(row,progress)[0]);
        sub.onclick=()=>showStep(row.id);
        details.append(sub);
      }
      list.append(details);
    }
  }
}

function projectLabel(project){
  if(project.text_kind)return project.text_kind==="art"?"文字建模 · 艺术":"文字建模 · 工程";
  return routeNames[project.route]||"自定义流程";
}
function renderResume(){
  const container=clear($("#resumeList"));
  if(!state.projects.length)container.append(node("p","muted","还没有项目。选择上方的制作方式开始。"));
  for(const project of state.projects){
    const b=node("button","resume");
    add(b,node("strong","",project.title),node("span","",projectLabel(project)),
        node("span","",versionStates[project.status]||"查看进度"),node("span","","打开 →"));
    b.title=project.id;
    b.onclick=()=>selectProject(project.id).catch(e=>toast(e.message,true));
    container.append(b);
  }
}
function clearJobWatch(){
  clearInterval(state.jobTimer);
  state.jobTimer=state.jobId=state.job=null;
}
function bindWorkflow(){
  $("#follow").onclick=()=>showStep(state.focus);
  $("#home").onclick=()=>{
    if(state.busy)return;
    clearJobWatch();
    studio.close();
    state.project=null;
    state.refreshSequence++;
    pruneViewers(new Set());
    $("#projectBreadcrumb").textContent="新建或继续制作";
    $("#dashboard").classList.add("is-hidden");
    $("#emptyState").classList.remove("is-hidden");
    refreshProjects().catch(e=>toast(e.message,true));
  };
  const dialog=$("#createDialog"),form=$("#createForm");
  $("#cancelCreate").onclick=()=>dialog.close();
  for(const btn of document.querySelectorAll("[data-route]"))btn.onclick=()=>{
    form.reset();
    const route=btn.dataset.route;
    form.dataset.route=route;
    $("#creationError").textContent="";
    $("#createHeading").textContent="新建"+routeNames[route]+"项目";
    $("#textProjectFields").hidden=route!=="text";
    form.elements.brief.required=route==="text";
    form.elements.text_kind.onchange=()=>{
      $("#textProjectExample").textContent=form.elements.text_kind.value==="mechanical"?
        "描述所需零件、尺寸和配合要求。创建后可读取外部 Agent 的通用实体计划，确认后建模并复测。":form.elements.text_kind.value==="planetary"?
        "例如：非圆行星齿轮，外径110毫米，蓝黄双色。当前支持三行星平面机构，实物约束和摩擦需试验。":form.elements.text_kind.value==="organizer"?
        "例如：设计一个两个隔层的桌面收纳盒，外部宽度180毫米。创建后核对打印空间和尺寸。":form.elements.text_kind.value==="art"?
        "保存描述后，可由外部工具建模并导入 GLB。":"支持圆形变径转接头。例如 A端内径80mm，B端内径60mm，A端插深20mm，B端插深15mm，过渡高度30mm，壁厚2mm。";
    };
    if(route==="text")form.elements.text_kind.onchange();
    dialog.showModal();
  };
  form.onsubmit=async event=>{
    event.preventDefault();
    if(state.busy)return;
    const route=form.dataset.route;
    const data={route,title:form.elements.title.value,directory:form.elements.directory.value};
    if(route==="text")Object.assign(data,{text_kind:form.elements.text_kind.value,brief:form.elements.brief.value});
    const submit=form.querySelector("[type=submit]");
    submit.disabled=state.busy=true;
    try{
      const result=await api("/api/projects",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
      dialog.close();
      state.busy=false;
      await refreshProjects();
      await selectProject(result.project);
    }catch(e){
      if(dialog.open)$("#creationError").textContent=e.message;
      else toast("项目已创建，请刷新项目列表。",true);
    }finally{state.busy=submit.disabled=false;}
  };
}

function editorField(parent,label,type,value,update){
  const control=node("input");
  control.type=type;
  if(type==="checkbox")control.checked=value;
  else control.value=value;
  control.oninput=()=>update(type==="checkbox"?control.checked:control.value);
  parent.append(add(node("label"),node("span","",label),control));
  return control;
}
async function renderColorEditor(box,input,submit){
  const editor=node("div","paint-editor");
  box.append(editor);
  const draft=state.drafts.paint||(state.drafts.paint={views:[],fallback:""});
  if(!draft.colors){
    try{
      const data=await api("/api/filaments?"+params({project:state.project,run:state.session.active_run}));
      if(state.drafts.paint!==draft||!editor.isConnected)return;
      if(draft.colors)return;
      draft.source=data.source_sha256;
      draft.inherited=data.regions||[];
      draft.regionError=data.region_error;
      if(data.face_count)draft.region={count:data.face_count,faces:new Set(),name:"",slot:1};
      draft.colors=data.colors.map((rgb,i)=>({rgb,slot:i+1,enabled:true,original:rgb}));
    }catch(e){
      editor.append(node("p","hint warning","无法读取工程耗材："+e.message));
      return;
    }
    for(const item of state.runRefs?.items||[]){
      const match=/^views\/(front|left|right|back|top|bottom)\.png$/.exec(item.path);
      if(!match||draft.views.some(v=>v.direction===match[1])||!item.exists||!item.rgba||item.invalid)continue;
      draft.views.push({image:item.path,direction:match[1],enabled:true,
        box:[0,0,item.width,item.height],width:item.width,height:item.height});
    }
  }
  const upload=plan=>{
    const transfer=new DataTransfer();
    transfer.items.add(new File([JSON.stringify(plan,null,2)],"color-plan.json",{type:"application/json"}));
    input.files=transfer.files;
    input.onchange();
    submit.click();
  };
  if(draft.region)renderRegionEditor(editor,draft,upload,submit);
  else if(draft.regionError)editor.append(node("p","hint",draft.regionError));
  if(!draft.views.length){
    if(!draft.region)editor.append(node("p","hint warning","按图上色需要先上传透明参考图，再新建版本。"));
    return;
  }
  add(editor,node("h3","","配置参考色与耗材槽"),
    node("p","","勾选要使用的耗材，点击色块设置参考图中对应的颜色。至少选择两种不同的参考色。"));
  const fallback=node("select");
  fallback.append(new Option("遇到无法判断的面时停止",""));
  for(const c of draft.colors){
    const line=node("div","paint-line");
    editorField(line,"槽 "+c.slot+" · "+c.original,"checkbox",c.enabled,v=>c.enabled=v);
    editorField(line,"参考色","color",c.rgb,v=>c.rgb=v);
    fallback.append(new Option("未确定的面全部使用槽 "+c.slot,c.slot));
    editor.append(line);
  }
  fallback.value=draft.fallback;
  fallback.onchange=()=>draft.fallback=fallback.value;
  add(editor,fallback,node("h3","","视图投影框"),
    node("p","","按图片像素填写模型的左、上、右、下边界。默认值为整张图，请手动核对并排除留白。"));
  for(const v of draft.views){
    const line=node("div","paint-line");
    editorField(line,SIDES[v.direction],"checkbox",v.enabled,x=>v.enabled=x);
    ["左","上","右","下"].forEach((label,i)=>{
      const field=editorField(line,label,"number",v.box[i],x=>v.box[i]=x);
      field.min=0;field.max=i%2?v.height:v.width;
    });
    editor.append(line);
  }
  const generate=node("button","button primary","生成并导入上色方案");
  generate.disabled=submit.disabled;
  generate.onclick=()=>{
    const views=draft.views.filter(v=>v.enabled);
    if(!views.length)return toast("需要已对齐的透明视图，请检查本版本参考图。",true);
    for(const v of views){
      const [l,t,r,b]=v.box.map(Number);
      if(v.box.includes("")||!(0<=l&&l<r&&r<=v.width&&0<=t&&t<b&&b<=v.height))
        return toast(SIDES[v.direction]+"投影框无效，请检查各边界。",true);
    }
    const palette=Object.fromEntries(draft.colors.filter(c=>c.enabled).map(c=>[c.slot,c.rgb.toUpperCase()]));
    const colors=Object.values(palette);
    if(colors.length<2||new Set(colors).size!==colors.length)return toast("请选择至少两种颜色，参考色不能重复。",true);
    const plan={schema:"fdm.recolor.views.v1",palette,
      views:views.map(v=>({image:v.image,direction:v.direction,box:v.box.map(Number)}))};
    if(draft.fallback){
      if(!palette[draft.fallback])return toast("请启用用于填充未确定面的耗材槽。",true);
      plan.unresolved_slot=Number(draft.fallback);
    }
    upload(plan);
  };
  add(editor,generate,node("p","muted","也可以直接导入已有的上色方案文件。"));
}

function renderRegionEditor(editor,draft,upload,submit){
  const r=draft.region;
  const query=params({project:state.project,run:state.session.active_run,source:draft.source});
  const url="/api/region-preview?"+query;
  const line=node("div","paint-line"),slot=node("select"),summary=node("p","hint");
  const save=node("button","button primary","导入局部改色方案");
  const clear=node("button","button","清空选区");
  r.refresh=()=>{
    summary.textContent="已选 "+r.faces.size+" 面，保护其余 "+(r.count-r.faces.size)+" 面";
    save.disabled=submit.disabled||r.loading||!r.faces.size||r.faces.size===r.count||!r.name.trim();
    clear.disabled=!!r.loading;
  };
  const name=editorField(line,"区域名称","text",r.name,v=>{r.name=v;r.refresh();});
  name.maxLength=80;
  editorField(line,"扩选相连同色面","checkbox",!!r.connected,v=>r.connected=v);
  for(const c of draft.colors)slot.append(new Option("改为槽 "+c.slot+" · "+c.original,c.slot));
  slot.value=r.slot;
  slot.onchange=()=>r.slot=Number(slot.value);
  line.append(add(node("label"),node("span","","目标耗材槽"),slot));
  const request=regionRequest(state.dialogue?.messages?.at(-1),state.session.active_run);
  const suggestions=node("div","paint-line");
  const available=draft.inherited.map(x=>x.name.trim());
  add(suggestions,node("p","hint","可在项目对话中输入「把正面改为槽 2」，再应用到同名选区。"+
    (available.length?" 可复用上版区域："+available.join("、"):"")));
  if(request){
    const apply=node("button","button","预填「"+request.name+"」→ 槽 "+request.slot);
    apply.onclick=()=>{
      if(r.loading)return;
      if(!draft.colors.some(c=>c.slot===request.slot))return toast("工程没有这个耗材槽。",true);
      const prior=draft.inherited.find(x=>x.name.trim()===request.name);
      if(r.name.trim()!==request.name||!r.faces.size){
        if(!prior)return toast("请先选择并命名该区域，再应用需求。",true);
        if(r.faces.size&&!window.confirm("用上版同名区域替换当前选区？"))return;
        r.faces=new Set(prior.faces);
        name.value=r.name=request.name;
        r.repaint?.();
      }
      slot.value=r.slot=request.slot;
      r.refresh();
    };
    suggestions.append(apply);
  }
  r.pick=async face=>{
    if(r.loading)return;
    r.loading=true;
    r.refresh();
    try{
      const faces=r.connected?(await api("/api/region-component?"+query+"&face="+face)).faces:[face];
      const remove=r.faces.has(face);
      for(const id of faces)remove?r.faces.delete(id):r.faces.add(id);
      r.repaint?.();
    }catch(e){toast(e.message,true);}
    finally{r.loading=false;r.refresh();}
  };
  clear.onclick=()=>{r.faces.clear();r.repaint?.();r.refresh();};
  save.onclick=()=>upload({schema:"fdm.recolor.regions.v1",source_sha256:draft.source,
    regions:[{name:r.name.trim(),faces:[...r.faces].sort((a,b)=>a-b),slot:r.slot}]});
  const view=acquireViewer(url,{prepare:()=>({models:[{url,label:"源工程"}],picker:r})});
  const fields=add(node("div","paint-region-fields"),line,summary,add(node("div","paint-actions"),save,clear));
  const assist=add(node("details","paint-extra"),node("summary","","使用项目对话填写选区"),suggestions);
  add(editor,node("h3","","局部改色"),node("p","","在模型上点选要改色的面。橙色只标记选区；导入方案后会显示目标耗材的颜色。"),
    add(node("div","paint-region-layout"),view,fields),assist);
  r.refresh();
}

function regionRequest(message,run){
  if(!run||message?.role!=="user"||message.binding?.run_id!==run)return null;
  const match=/^把(.{1,80}?)改为槽\s*([1-8])$/.exec(message.text.trim());
  if(!match||!match[1].trim())return null;
  return {name:match[1].trim(),slot:Number(match[2])};
}

// Run evidence is fetched on demand. Keep nominal requirements separate from measured gaps.
function gearComparison(previous,current){
  function metrics(record){
    const plan=record?.plan,goal=plan?.goal,row=record?.trace?.at(-1);
    if(plan?.schema!=="fdm.planetary.v1"||!Number.isFinite(goal?.gap)||goal.gap<=0||
      typeof goal.carrier!=="boolean"||row?.failed?.length!==0||!Number.isInteger(row.samples)||row.samples<=0||
      ![row.collisions,row.under_gap].every(n=>Number.isInteger(n)&&n>=0&&n<=row.samples))
      throw new Error("齿轮运动证据不完整，不能对比");
    let bearing="无保持架";
    if(goal.carrier){
      const gaps=["ring","sun","planet0","planet1","planet2"].map(key=>row.bearings?.[key]?.gap_mm);
      if(!gaps.every(n=>Number.isFinite(n)&&n>=0))throw new Error("保持架间隙记录缺失，不能对比");
      bearing=Math.min(...gaps).toFixed(3);
    }
    return {bearing,gap:goal.gap,samples:row.samples,collisions:row.collisions,under:row.under_gap};
  }
  const a=metrics(previous),b=metrics(current);
  return "保持架最小间隙 "+a.bearing+" → "+b.bearing+(b.bearing==="无保持架"?"":" mm")+
    " · 目标间隙 "+a.gap+" → "+b.gap+" mm · 干涉次数 / 采样数 "+a.collisions+"/"+a.samples+
    " → "+b.collisions+"/"+b.samples+" · 间隙不足 "+a.under+" → "+b.under+" 次。仅反映各版采样。";
}

// Visual emphasis only. Execution and approval stay with the original controls.
function preferredAction({editing,stage},available){
  const order=["proposal","local",stage&&"stage","cadCreate","cadPreview","boxConfirm","gear","boxPlan",
    "boxExternal",editing&&"message","panel","intake","review","newRun","stage","message"];
  return order.find(id=>id&&available.has(id));
}

function bindTaskEmphasis(){
  const root=$("#dashboard");
  const targets={
    proposal:"#studioProposal .primary",
    cadCreate:"#cadCreate",cadPreview:"#cadPreview",boxConfirm:"#boxConfirm",
    gear:"#gearApply",boxPlan:"#boxPlan button[type=submit]",boxExternal:"#boxExternal",
    intake:"#intakeModel",message:"#messageForm button",review:"#studioPlan .primary",
    stage:"#stageInspector .primary",newRun:"#newRunButton"
  };
  const first=selector=>Array.from(root.querySelectorAll(selector)).find(el=>
    !el.disabled&&el.getClientRects().length);
  let queued=false,previous;
  function sync(){
    queued=false;
    const active=document.activeElement;
    const local=active?.closest("#delivery,#assemblyPanel,#candidatePanel,#messages");
    const actions=new Map();
    for(const [id,selector] of Object.entries(targets)){
      const element=first(selector);
      if(element)actions.set(id,element);
    }
    const localAction=local&&first("#"+local.id+" .primary");
    if(localAction)actions.set("local",localAction);
    const panel=first("#delivery .primary,#candidatePanel[open] .primary,#assemblyPanel[open] .primary");
    if(panel)actions.set("panel",panel);
    const editingModel=!!$("#messageText").value.trim()||!!$("#studioAttachment").childElementCount||active===$("#messageText");
    if(state.session?.active_run)actions.delete("newRun");
    const id=preferredAction({
      editing:editingModel,
      stage:!!active?.closest("#stageInspector")||!!state.selectedStage&&!active?.closest("#studio")
    },actions);
    const selected=actions.get(id);
    if(previous===selected)return;
    previous?.removeAttribute("data-main-action");
    selected?.setAttribute("data-main-action","");
    previous=selected;
  }
  function schedule(){
    if(!queued){queued=true;requestAnimationFrame(sync);}
  }
  // Preview, evidence and plan forms also arrive outside renderDashboard.
  new MutationObserver(schedule).observe(root,{subtree:true,childList:true,attributes:true,
    attributeFilter:["hidden","disabled","open","class"]});
  for(const event of ["focusin","focusout","input"])root.addEventListener(event,schedule);
  schedule();
}

// Match the source types accepted by core/spatial.py and the gear planner.
function selectionTool(meta,generator,agentDesign){
  if(meta.kind==="cad")return "选择内壁";
  if(meta.parts)return "零件改色";
  if(meta.mount)return "选择孔壁";
  if(meta.kind==="paint"||meta.colors)return "选择改色区域";
  if(meta.kind==="mesh"&&generator==="manual"&&!agentDesign)return "选择区域";
  return null;
}
