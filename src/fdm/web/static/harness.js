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
  if(!$("#boxOverrides").children.length){
    for(const [key,label] of Object.entries({width:"外宽",depth:"外深",height:"外高",wall:"壁厚与底厚",cells:"分格数"})){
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
        if(path==="external"){
          form.reset();
          ["x","y","z"].forEach((key,i)=>{form.elements[key].value=g.bed[i];});
          for(const field of $("#boxOverrides").querySelectorAll("input"))field.value=g[field.name];
        }
        status.textContent=(result.planner==="rules"?"规则规划":result.planner==="external"?"外部 Agent":result.planner)+" · 外形 "+[g.width,g.depth,g.height].join(" × ")+" mm · "+g.cells+" 格 · 壁厚与底厚 "+g.wall+" mm";
        status.append(node("p","","授权范围为建模、复测与规则修正，最多 "+result.attempts+" 轮、"+result.seconds+" 秒。通过后创建新版本，等待人工审核。"));
        status.append(add(node("details"),node("summary","","查看实体指令"),node("pre","",result.program.map(row=>row.join(" ")).join("\n"))));
        confirm.hidden=false;
        return;
      }
      if(result.run_id){
        await refreshSession();
        if(state.project!==project||state.session.active_run!==result.run_id)return;
      }
      const id=result.run_id||run;
      status.textContent=result.status==="blocked"?"复测未通过，未创建版本。":"建模时复测通过 · 仅核对几何与打印空间，尚未验证切片或实物。";
      for(const [i,row] of result.trace.entries()){
        const names={cells:"分格或壁厚",bed:"打印范围",dimensions:"尺寸",valid:"实体",stl:"STL",glb:"GLB"};
        status.append(node("p","","第 "+(i+1)+" 轮 · "+row.size_mm.join(" × ")+" mm · "+(row.failed.length?row.failed.map(k=>names[k]).join("、")+"未通过":"六项复测通过")+(row.repair?" · "+row.repair:"")));
      }
      if(result.status!=="blocked"){
        for(const file of ["body.step","body.stl","body.glb","record.json"]){
          const link=node("a","",file);
          link.href="/api/design-evidence?"+params({project,run:id,file});
          status.append(link);
        }
      }
    }catch(e){if(state.project===project)status.textContent=e.message;}
    finally{state.busy=false;for(const el of form.elements)el.disabled=false;}
  }
  form.onsubmit=e=>{
    e.preventDefault();
    const data=new FormData(form),options={bed:["x","y","z"].map(k=>Number(data.get(k))),local:data.get("planner")==="local"};
    for(const field of $("#boxOverrides").querySelectorAll("input"))if(field.value)options[field.name]=Number(field.value);
    request("plan",{params:options});
  };
  confirm.onclick=()=>{if(boxPlan)request("execute",{plan:boxPlan,confirmed:true});};
  $("#boxExternal").onclick=()=>request("external");
  inspect.onclick=()=>request("evidence");
}
