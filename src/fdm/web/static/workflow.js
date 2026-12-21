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
  ["导入模型","准备参考图和单色工程",["source"]],
  ["配置颜色","对齐视图并选择耗材槽",["color-plan"]],
  ["模型上色","检查上色结果和遗漏区域",["recolor"]],
  finishing
];

// Aggregate only for display. Every action still targets a snapshot stage.
function workflowGroups(progress,route,started){
  const definitions=route==="recolor"?coloring:modeling;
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
function showStep(id){
  const progress=state.session.progress;
  state.selectedStage=id===state.focus?null:id;
  renderStages(progress);
  renderDetails(progress);
}
function renderStages(progress){
  const list=clear($("#stageList"));
  const selected=state.selectedStage||state.focus;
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
    $("#preset").hidden=route!=="reconstruction";
    $("#textKind").hidden=route!=="text";
    form.elements.brief.required=route==="text";
    form.elements.text_kind.onchange=()=>{
      $("#routeHelp").textContent=form.elements.text_kind.value==="art"?
        "保存描述后，可由外部工具建模并导入 GLB。":"当前可记录工程需求。参数化 CAD 和尺寸复测尚未接入。";
    };
    $("#routeHelp").textContent=route==="recolor"?
      "请准备已对齐的透明参考图和未切片的单网格拓竹工程。先上传图片，再创建版本并导入工程。":
      "先创建项目并准备素材。使用默认流程时，需自行生成并导入 GLB 模型。";
    if(route==="text")form.elements.text_kind.onchange();
    dialog.showModal();
  };
  form.onsubmit=async event=>{
    event.preventDefault();
    if(state.busy)return;
    const data=Object.fromEntries(new FormData(form));
    data.route=form.dataset.route;
    data.name=data.name.trim()||"model-"+newRequestId().slice(0,12);
    form.elements.namedItem("name").value=data.name;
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
      if(state.drafts.paint!==draft)return;
      if(!draft.colors)draft.colors=data.colors.map((rgb,i)=>({rgb,slot:i+1,enabled:true,original:rgb}));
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
    const transfer=new DataTransfer();
    transfer.items.add(new File([JSON.stringify(plan,null,2)],"color-plan.json",{type:"application/json"}));
    input.files=transfer.files;
    input.onchange();
    submit.click();
  };
  add(editor,generate,node("p","muted","也可以直接导入已有的上色方案文件。"));
}
