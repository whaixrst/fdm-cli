"use strict";

let boxContext,boxProject,boxPlan,boxSequence=0;
function renderHarness(enabled){
  $("#harness").hidden=!enabled;
  const form=$("#boxPlan"),status=$("#boxStatus"),confirm=$("#boxConfirm"),inspect=$("#boxEvidence");
  const context=enabled?state.dialogue.context_id:null;
  if(boxContext===context)return;
  boxContext=context;
  boxSequence++;
  boxPlan=null;
  confirm.hidden=true;
  clear(status);
  if(!enabled){boxProject=null;return;}
  if(boxProject!==state.project)form.reset();
  boxProject=state.project;
  inspect.hidden=!state.session.agent_design;
  form.elements.planner.options[1].disabled=!state.dialogue.local_model;
  const mechanical=state.dialogue.text_kind==="mechanical";
  const gear=state.dialogue.text_kind==="planetary";
  $("#harness h2").textContent=gear?"非圆行星齿轮":"收纳盒设计";
  $("#harness small").textContent=gear?"三颗行星轮 · 按零件配色 · 毫米":"等宽并排分格 · 敞口 · 毫米";
  $("#boxPlan p").textContent=gear?"填写扣除边距后的可用打印空间。默认厚度 8 mm，最小间隙 0.3 mm。一体打印方案含四根轴、外圈止挡和桥接臂，需核对桥接能力。":"填写扣除边距后的可用打印空间。模型宽度和分格数从项目对话提取，可在下方调整。";
  $("#boxPlan summary").textContent=gear?"调整外径、厚度和间隙":"指定模型尺寸和分格";
  for(const el of form.querySelectorAll(".box-fields,details,select[name=planner],button[type=submit]"))el.hidden=mechanical;
  if(mechanical){
    $("#harness h2").textContent="机械装配设计";
    $("#harness small").textContent="独立实体 · 毫米";
    $("#boxPlan p").textContent="读取外部 Agent 计划，核对打印空间、零件范围、圆柱探针和运动条件。尺寸与间隙按毫米计，角度按度计。";
  }
  $("#bodyFilament").hidden=mechanical||gear;
  $("#gearControls").hidden=!gear;
  const last=state.dialogue.messages.at(-1),picked=last?.selection?.parts;
  $("#gearPaint").hidden=!(gear&&picked&&last.id===state.dialogue.pending_id&&last.binding.run_id===state.session.active_run);
  if(picked)$("#pickedGear").textContent="已选 "+picked.map(gearName).join("、")+" · 改色作用于整个零件";
  revision(state.dialogue.design_failure);
  function revision(failure){
    $("#gearRetry").hidden=!(gear&&failure);
    if(!failure)return;
    $("#gearFailure").textContent="上次复测未通过 · "+failure.failed.join("、")+"。修订沿用原尺寸和验收条件，仅调整偏移量。";
    $("#gearRevise").onclick=()=>request("plan",{params:{revision_of:failure.id,local:form.elements.planner.value==="local"}});
  }
  if($("#boxOverrides").dataset.kind!==state.dialogue.text_kind){
    clear($("#boxOverrides"));
    $("#boxOverrides").dataset.kind=state.dialogue.text_kind;
    for(const [key,label] of Object.entries(gear?{diameter:"外径",height:"厚度",gap:"最小间隙",teeth:"行星轮齿数"}:{width:"外宽",depth:"外深",height:"外高",wall:"壁厚与底厚",cells:"分格数"})){
      const field=node("input");
      field.name=key;
      field.type="number";
      field.step=key==="cells"?"1":"any";
      field.placeholder="自动";
      $("#boxOverrides").append(add(node("label"),node("span","",label),field));
    }
  }
  const project=state.project;
  function reset(){
    boxPlan=null;
    confirm.hidden=true;
    clear(status);
    boxSequence++;
  }
  form.oninput=reset;
  async function request(path,payload){
    if(state.busy||runningJob())return;
    const seq=++boxSequence;
    const run=state.session.active_run;
    state.busy=true;
    confirm.hidden=true;
    status.textContent=path==="execute"?"正在建模并复测导出文件，必要时会自动修正…":"正在核对…";
    for(const el of form.elements)el.disabled=true;
    try{
      const result=await api("/api/design-"+path+(payload?"":"?"+params({project,run})),payload?
        {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({project,...payload})}:{});
      if(seq!==boxSequence||project!==state.project)return;
      if(path==="plan"||path==="external"){
        if(context!==result.context_id)throw new Error("项目已更新，请刷新后重新规划。");
        boxPlan=result;
        const g=result.goal;
        if(path==="external"||result.paint||result.trial_id||result.revision_of){
          form.reset();
          if(gear)form.elements.mount.value=g.carrier?"held":"free";
          ["x","y","z"].forEach((key,i)=>{form.elements[key].value=g.bed[i];});
          for(const field of $("#boxOverrides").querySelectorAll("input"))field.value=g[field.name];
        }
        status.textContent=gear?((result.paint?"零件改色":result.planner==="external"?"外部 Agent":result.planner==="rules"?"规则规划":result.planner)+" · 外径 "+g.diameter+" mm · 厚 "+g.height+" mm · 最小间隙 "+g.gap+" mm · "+result.program.teeth+" 齿 · "+(g.carrier?"带保持架":"自由零件")+" · 偏移 "+result.program.offset+" mm"):(result.planner==="rules"?"规则规划":result.planner==="external"?"外部 Agent":result.planner)+" · 外形 "+[g.width,g.depth,g.height].join(" × ")+" mm · "+g.cells+" 格 · 壁厚与底厚 "+g.wall+" mm";
        if(mechanical){
          status.textContent="外部 Agent · "+g.bounds.length+" 个零件 · 打印空间 "+g.bed.join(" × ")+" mm";
          if(g.rotation)status.append(node("p","","零件 "+g.rotation[0]+" 绕竖轴转动 "+g.rotation[3]+"° · 最小间隙 "+g.rotation[4]+" mm"));
          const {slice_risk:risk,...dependencies}=result.dependencies||{};
          if(risk)status.append(node("p","support-access","复测原版第 "+risk.input.layer+" 层附近的 "+risk.before.risk+" 段桥接或悬垂 · 模型 XYZ "+risk.region_mm.map(p=>p.join(", ")).join(" 至 ")+" mm。新版需另行确认切片。"));
          status.append(node("pre","",JSON.stringify({目标:g,版本依赖:result.dependencies&&dependencies,验收项:result.checks,条件修正:result.repairs},null,2)));
        }
        if(result.body_filament)status.append(node("p","","单色制造目标 · "+result.body_filament.material+" · "+result.body_filament.color_hex+"。生成工程后仍需核对实际耗材。"));
        if(gear){
          colorKey(status,g.colors);
          if(result.paint)status.append(node("p","","仅调整 "+result.paint.parts.map(gearName).join("、")+"，将核对原版和新版 STL 是否完全一致。"));
          if(result.trial_id)status.append(node("p","","按本版试打反馈建议将设计间隙从 "+result.previous_gap+" mm 调至 "+g.gap+" mm。仅作试验，保留其余目标，确认后生成新版本。"));
          if(result.revision_of)status.append(node("p","","根据上轮复测提出新计划，仍需确认后执行。"));
          if(g.carrier)status.append(node("p","","保持架含上跨连接臂，需在切片中检查悬空桥接，避免支撑粘连。"));
        }
        status.append(node("p","","授权范围为建模、复测与规则修正，最多 "+result.attempts+" 轮、"+result.seconds+" 秒。通过后创建新版本，等待人工审核。"));
        status.append(add(node("details"),node("summary","","查看实体指令"),node("pre","",(gear||mechanical)?JSON.stringify(result.program):result.program.map(row=>row.join(" ")).join("\n"))));
        confirm.hidden=false;
        return;
      }
      if(result.run_id){
        await refreshSession();
        if(state.project!==project||state.session.active_run!==result.run_id)return;
      }
      const id=result.run_id||run;
      status.textContent=result.status==="blocked"?"复测未通过，未创建版本。":"建模时复测通过 · 仅核对几何与打印空间，尚未验证切片或实物。";
      if(mechanical)status.textContent=result.status==="blocked"?"机械复测未通过，未创建版本。请让 Agent 根据失败报告修订。":"实体及约定检查通过。运动采样仅覆盖指定角度，尚未验证切片或实物。";
      if(gear)status.textContent=result.status==="blocked"?"运动复测未通过，未创建版本。":"平面运动采样通过 · 仍需验证实物保持、传动和打印误差。";
      for(const [i,row] of result.trace.entries()){
        if(gear){
          status.append(node("p","","第 "+(i+1)+" 轮 · "+row.samples+" 个角度 · 干涉 "+row.collisions+" 次 · 间隙不足 "+row.under_gap+" 次 · 超出接近范围 "+row.out_of_reach+" 次"+(row.repair?" · "+row.repair:"")+(row.failed.length&&!row.repair?" · 请核对装配文件与计划参数":"")));
          continue;
        }
        if(mechanical){
          if(row.translation){
            const t=row.translation;
            status.append(node("p","","第 "+(i+1)+" 轮滑动 · "+t.samples+" 个位置 · 最小受限间隙 "+t.minimum_mm.toFixed(3)+" mm · 卡扣峰值干涉 "+t.peak_mm3.toFixed(3)+" mm³，仅作几何检查。"));
          }
          const motion=row.samples?" · "+row.samples+" 个角度 · 最小间隙 "+row.minimum_mm.toFixed(3)+" mm":"";
          status.append(node("p","","第 "+(i+1)+" 轮 · "+row.size_mm.join(" × ")+" mm"+motion+(row.failed.length?" · 未通过 "+row.failed.join("、"):" · 通过")));
          continue;
        }
        const names={cells:"分格或壁厚",bed:"打印范围",dimensions:"尺寸",valid:"实体",stl:"STL",glb:"GLB"};
        status.append(node("p","","第 "+(i+1)+" 轮 · "+row.size_mm.join(" × ")+" mm · "+(row.failed.length?row.failed.map(k=>names[k]).join("、")+"未通过":"六项复测通过")+(row.repair?" · "+row.repair:"")));
      }
      if(gear){
        const row=result.trace.at(-1);
        revision(result.diagnosis_id?{id:result.diagnosis_id,failed:row.failed}:null);
        if(row.bearings&&Object.keys(row.bearings).length){
          status.append(node("p","","保持架最小间隙 "+Math.min(...Object.values(row.bearings).map(v=>v.gap_mm)).toFixed(3)+" mm · 双向止挡"+(row.checks.retention?"通过":"未通过")+" · 最长桥接约 "+row.bridge_span_mm+" mm，需试打。"));
        }
        colorKey(status,result.plan.goal.colors);
        motionView(status,row,result.plan.goal);
      }
      if(result.status!=="blocked"){
        for(const file of [gear?"body.3mf":"body.step","body.stl","body.glb","record.json"]){
          const link=node("a","",file);
          link.href="/api/design-evidence?"+params({project,run:id,file});
          status.append(link);
        }
        if(gear){
          renderGearComparison(status,project,id,result);
          paintBlank(status,project,id);
        }
      }
    }catch(e){if(state.project===project)status.textContent=e.message;}
    finally{state.busy=false;for(const el of form.elements)el.disabled=false;}
  }
  form.onsubmit=e=>{
    e.preventDefault();
    if(mechanical)return;
    const data=new FormData(form),options={bed:["x","y","z"].map(k=>Number(data.get(k))),local:data.get("planner")==="local"};
    if(!gear&&data.get("bodyMaterial"))options.body_filament={material:data.get("bodyMaterial"),color_hex:data.get("bodyColor").toUpperCase()};
    if(gear&&data.get("mount")!=="auto")options.carrier=data.get("mount")==="held";
    for(const field of $("#boxOverrides").querySelectorAll("input"))if(field.value)options[field.name]=Number(field.value);
    request("plan",{params:options});
  };
  confirm.onclick=()=>{if(boxPlan)request("execute",{plan:boxPlan,confirmed:true});};
  $("#boxExternal").onclick=()=>request("external");
  if(gear)trialProposal=async id=>{
    studio.editMode(true);
    await request("plan",{params:{trial_id:id}});
    $("#boxStatus").scrollIntoView({block:"center"});
  };
  $("#gearApply").onclick=()=>request("plan",{params:{paint_selection:$("#gearColor").value}});
  inspect.onclick=()=>request("evidence");
}

function renderGuidance(info){
  const host=$("#domainGuide");
  if(!info){clear(host);return;}
  const routes={parametric:"参数化建模",generative:"生成式建模",hybrid:"混合建模",modification:"模型改造",colorization:"模型上色"};
  const phases={engineering:"工程方案",goal:"目标确认",modeling:"建模",optimization:"打印优化",verification:"复核",slicing:"切片与工程"};
  host.textContent=routes[info.workflow]+" · "+phases[info.phase]+(info.missing.length?"　待完成 "+info.missing.join("、"):"");
}

function gearName(key){
  return ({ring:"内齿圈",sun:"太阳轮",carrier:"保持架",planet0:"行星轮 1",planet1:"行星轮 2",planet2:"行星轮 3"})[key]||key;
}
function colorKey(host,colors){
  if(!colors)return;
  const key=node("div","gear-key");
  for(const [name,color] of Object.entries(colors)){
    const swatch=node("canvas");swatch.width=swatch.height=14;
    const ctx=swatch.getContext("2d");ctx.fillStyle=color;ctx.fillRect(0,0,14,14);
    key.append(add(node("span"),swatch,node("span","",gearName(name)+" "+color)));
  }
  host.append(key);
}
function motionView(host,row,goal){
  const panel=node("div","gear-motion"),canvas=node("canvas"),slider=node("input"),play=node("button","button","播放运动"),label=node("span");
  canvas.width=canvas.height=640;
  canvas.setAttribute("aria-label","从装配文件复测的齿轮截面");
  slider.type="range";slider.min="0";slider.max="359.5";slider.step="0.5";slider.value=row.first_failure?.angle??0;
  slider.setAttribute("aria-label","行星轮转角");
  const paths=Object.entries(row.contours).map(([name,loops])=>{
    const path=new Path2D();
    for(const loop of loops){
      loop.forEach(([x,y],i)=>i?path.lineTo(x,y):path.moveTo(x,y));
      path.closePath();
    }
    return [name,path];
  });
  const ctx=canvas.getContext("2d"),unit=Math.PI/180;
  function draw(){
    const b=Number(slider.value),delta=2*Math.sin(3*b*unit);
    label.textContent="行星轮 "+b.toFixed(1)+"° · 固定中心，指定轨迹";
    ctx.resetTransform();ctx.clearRect(0,0,640,640);ctx.translate(320,320);
    ctx.scale(600/goal.diameter,-600/goal.diameter);
    for(const [name,path] of paths){
      ctx.save();
      const planet=name.startsWith("planet");
      if(planet){
        const phase=Number(name.at(-1))*120*unit,r=row.pitch_radius_mm??goal.diameter*32/110;
        const x=r*Math.cos(phase),y=r*Math.sin(phase);
        ctx.translate(x,y);ctx.rotate(b*unit);ctx.translate(-x,-y);
      }else if(name!=="carrier")ctx.rotate(unit*(name==="sun"?-b+delta:(b+delta)/3));
      ctx.fillStyle=goal.colors?.[name]??(planet?"#FFCA32":"#2666CE");
      ctx.fill(path,"evenodd");
      ctx.restore();
    }
  }
  let playing=false,last=0;
  function tick(now){
    if(!playing||!panel.isConnected)return;
    if(now-last>28){slider.value=(Number(slider.value)+1)%360;draw();last=now;}
    requestAnimationFrame(tick);
  }
  play.onclick=()=>{playing=!playing;play.textContent=playing?"暂停":"播放运动";if(playing)requestAnimationFrame(tick);};
  slider.oninput=draw;
  host.append(add(panel,canvas,add(node("div"),label,slider,play,node("p","","拖动查看复测截面。仅演示几何轨迹，未模拟受力、摩擦和实际传动。"))));
  draw();
}

function paintBlank(host,project,run){
  const panel=node("details"),input=node("input"),submit=node("button","button","生成涂色工程副本"),message=node("p");
  input.type="file";input.accept=".3mf";
  input.setAttribute("aria-label","未切片的拓竹工程");
  submit.onclick=async()=>{
    const file=input.files[0];
    if(!file){message.textContent="请先选择工程文件。";return;}
    submit.disabled=true;
    message.textContent="正在核对零件、三角面和耗材颜色…";
    try{
      const response=await fetch("/api/gear-paint?"+params({project,run}),{method:"POST",headers:{"X-FDM-Token":state.token},body:file});
      if(!response.ok)throw new Error((await response.json()).error||"工程校验失败");
      const fileUrl=URL.createObjectURL(await response.blob());
      if(panel.isConnected&&state.project===project&&state.session.active_run===run){
        const download=node("a");
        download.href=fileUrl;download.download="gear-painted.3mf";download.click();
        message.textContent="已生成未切片副本，请在拓竹工作室检查颜色、桥接与耗材。";
      }
      setTimeout(()=>URL.revokeObjectURL(fileUrl),30000);
    }catch(e){message.textContent=e.message;}
    finally{submit.disabled=false;}
  };
  host.append(add(panel,node("summary","","将零件颜色转入拓竹工程"),node("p","","把本版 body.stl 作为单一模型导入，保留网格、比例和朝向，配置上方同色耗材后保存未涂色、未切片的 3MF。"),input,submit,message));
}

function renderGearComparison(host,project,run,record){
  const choices=state.session.runs.filter(item=>item.id!==run);
  if(!choices.length)return;
  const select=node("select"),compare=node("button","button","对比运动间隙");
  select.setAttribute("aria-label","选择齿轮对照版本");
  for(const item of choices)select.add(new Option(item.id,item.id));
  const parent=record.plan.paint?.parent;
  if(parent&&choices.some(item=>item.id===parent))select.value=parent;
  compare.type="button";
  const report=node("p","hint");
  select.onchange=()=>clear(report);
  compare.onclick=async()=>{
    const other=select.value;
    const active=()=>host.contains(report)&&state.project===project&&state.session.active_run===run;
    compare.disabled=select.disabled=true;
    report.textContent="正在核对两版模型与复测记录…";
    try{
      const [previous,current]=await Promise.all([other,run].map(id=>api("/api/design-evidence?"+params({project,run:id}))));
      if(active())report.textContent=other.slice(-8)+" → "+run.slice(-8)+" · "+gearComparison(previous,current);
    }catch(e){if(active())report.textContent=e.message;}
    finally{select.disabled=compare.disabled=false;}
  };
  add(host,add(node("div","studio-views"),select,compare),report);
}
