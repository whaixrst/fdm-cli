"use strict";

let deliveryKey,deliverySequence=0,trialProposal;
function bindDelivery(){
  const key=[state.project,state.session.active_run,state.dialogue?.context_id].join("|");
  const panel=$("#delivery"),open=$("#openDelivery");
  open.hidden=!state.session.active_run||!state.dialogue;
  if(key!==deliveryKey){
    deliveryKey=key;
    deliverySequence++;
    panel.hidden=true;
    clear($("#deliveryBody"));
  }
  $("#closeDelivery").onclick=()=>{deliverySequence++;panel.hidden=true;};
  open.onclick=$("#checkDelivery").onclick=()=>loadDelivery();
}
async function loadDelivery(){
  const seq=++deliverySequence,project=state.project,run=state.session.active_run;
  const body=$("#deliveryBody");
  const current=()=>seq===deliverySequence&&project===state.project&&state.session?.active_run===run;
  const post=(suffix,extra={})=>api("/api/delivery"+suffix,{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({project,run,...extra})});
  $("#deliveryVersion").textContent="当前版本 · "+run;
  $("#delivery").hidden=false;
  body.textContent="正在核对冻结输入、模型和制造证据…";
  try{
    const data=await post("");
    if(!current())return;
    if(data.context_id!==state.dialogue.context_id)throw new Error("版本或对话已更新，请刷新后重新核对。");
    clear(body);
    const {design,gate,screen,profile,diagnostic,manufacturing}=data;
    const title=manufacturing?"制造证据已通过":gate.ok?"结构归档已通过":"交付条件尚未满足";
    const banner=add(node("div","delivery-banner"+(gate.ok?" ready":"")),node("strong","",title),
      node("span","",manufacturing?"仍需核对实际机器与耗材。":gate.ok?"本版只满足归档条件。":"下方模型仅供核对，尚未发布。"));
    const download=node("button","button","下载核对报告");
    download.onclick=()=>{
      const link=node("a");
      link.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
      link.download=run+"-delivery.json";link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    };
    banner.append(download);body.append(banner);
    const columns=node("div","delivery-columns");
    const evidence=node("div"),prep=node("div");
    body.append(add(columns,evidence,prep));
    const line=(label,value,ok=false)=>evidence.append(add(node("div","delivery-line"),node("span","",label),node("strong",ok?"verified":"",value)));
    evidence.append(node("h3","","本版验收"));
    line("模型与尺寸",design?design.size_mm.join(" × ")+" mm":gate.checks.dimensions?"已复测":"需核对",!!(design||gate.checks.dimensions));
    line("功能验证",design?.samples?design.samples+" 个角度采样通过":gate.checks.assembly?"装配已复核":"未提供专项证据",!!(design?.samples||gate.checks.assembly));
    line("工程及刀路",data.slice_verified?"切片证据已核对":"缺少完整制造证据",data.slice_verified);
    line("最终审核",data.review==="approved"?"已记录审核":"待人工确认");
    line("实物验证",data.trials.length?data.trials.length+" 条反馈 · 未认证":"待试打");
    if(gate.issues.length){
      const list=add(node("details"),node("summary","","查看 "+gate.issues.length+" 项待办与阻断原因"));
      for(const issue of gate.issues)list.append(node("p","",issue));
      evidence.append(list);
    }
    evidence.append(node("h3","","模型与记录"));
    const links=node("div","delivery-links");
    for(const f of data.files){
      const designFile=f.source==="design",link=node("a","",f.path);
      link.title=f.sha256;
      link.href=(designFile?"/api/design-evidence?":"/api/artifact?")+params({project,run,sha256:f.sha256,[designFile?"file":"path"]:f.path});
      links.append(link);
    }
    evidence.append(data.files.length?links:node("p","","当前版本还没有可下载文件。"));
    prep.append(node("h3","","打印准备"));
    if(profile)prep.append(node("p","",profile.printer+" · "+profile.material+" · 喷嘴 "+profile.nozzle+" mm · 层高 "+profile.layer+" mm"));
    if(screen){
      prep.append(node("p","",screen.up?"建议朝向 "+screen.up+" · 悬垂投影约 "+screen.support_mm2+" mm²":"暂无可用摆放方向"));
      if(screen.bed_mm)prep.append(node("p","","可用空间 "+screen.bed_mm.join(" × ")+" mm"));
      if(screen.wall_samples)prep.append(node("p","","对向距离最小采样值 "+screen.wall_proxy_mm+" mm，共 "+screen.wall_samples+" 个有效样本。尖角也会产生小值，需复核截面。"));
      if(screen.bridge_span_mm)prep.append(node("p","","最长桥接估计 "+screen.bridge_span_mm+" mm"));
      if(screen.orientations.length){
        const directions=add(node("details"),node("summary","","对比六个方向"));
        for(const o of screen.orientations){
          directions.append(node("p","",o.up+"　"+(o.eligible?"悬垂投影 "+o.projected_support_mm2.toFixed(1)+" mm² · 接触 "+o.contact_mm2.toFixed(1)+" mm²":o.fits?"接触不足":"超出平台")));
        }
        prep.append(directions);
      }
    }
    if(data.layout){
      const {plates,bed_mm,spacing_mm,material,profile_verified}=data.layout;
      prep.append(node("h3","","拆件排盘建议 · "+plates.length+" 盘"),node("p","",bed_mm.join(" × ")+" mm · "+material+" · 件距 "+spacing_mm+" mm"));
      if(!profile_verified)prep.append(node("p","delivery-risk","本版机型或材料配置尚未验证。"));
      for(const [i,parts] of plates.entries()){
        const canvas=node("canvas");
        const scale=Math.min(380/bed_mm[0],230/bed_mm[1]);
        canvas.width=Math.ceil(bed_mm[0]*scale);canvas.height=Math.ceil(bed_mm[1]*scale);
        canvas.setAttribute("aria-label","第 "+(i+1)+" 盘零件包围盒");
        const ctx=canvas.getContext("2d");
        ctx.fillStyle="#edf3f8";ctx.fillRect(0,0,canvas.width,canvas.height);
        prep.append(node("p","","第 "+(i+1)+" 盘"),canvas);
        for(const [j,part] of parts.entries()){
          const x=part.x_mm*scale,y=(bed_mm[1]-part.y_mm-part.size_mm[1])*scale;
          const w=part.size_mm[0]*scale,h=part.size_mm[1]*scale;
          ctx.fillStyle=j%2?"#226e77":"#295e87";ctx.fillRect(x,y,w,h);
          ctx.fillStyle="white";ctx.textAlign="center";ctx.font="13px sans-serif";
          if(w>18&&h>18)ctx.fillText(j+1,x+w/2,y+h/2+4);
          prep.append(node("p","",(j+1)+" · "+part.name+" · "+part.up+" · 左下角 ("+part.x_mm.toFixed(1)+", "+part.y_mm.toFixed(1)+") mm"));
        }
        const link=node("a","button","下载第 "+(i+1)+" 盘 3MF");
        link.href="/api/delivery-plate?"+params({project,run,baseline:data.baseline,plate:i+1});
        prep.append(link);
      }
      prep.append(node("p","","按零件包围盒预排，导出独立零件，不含设备参数和刀路。请在切片器复核裙边、支撑、禁区和擦料塔。"));
      const compareTrial=node("button","button","比较拆件试打偏差");
      compareTrial.onclick=()=>openTrial(project,run);
      prep.append(compareTrial);
    }
    if(data.analysis){
      const a=data.analysis.manufacturability;
      prep.append(node("p","","制造分析 · 初始悬垂占比 "+(a.overhang_area_ratio==null?"待测":(a.overhang_area_ratio*100).toFixed(1)+"%")+" · 对向距离 "+(a.min_opposing_surface_mm??"待测")+" mm"));
    }
    if(data.plan)prep.append(node("p","","制造方案 · "+(data.plan.decision||data.plan.unavailable)+" "+(data.plan.operations||[]).join("、")));
    for(const warning of [...data.warnings,...(screen?.warnings||[])])prep.append(node("p","delivery-risk",warning));
    for(const slice of data.slices)showPlates(prep,slice,"当前工程 · 切片预估");
    if(design?.samples){
      const compare=add(node("details"),node("summary","","核对外部多色切片"));
      const input=node("input"),check=node("button","button","核对本版配色与刀路"),result=node("div");
      input.type="file";input.accept=".3mf";input.setAttribute("aria-label","已切片的多色工程");
      input.onchange=()=>{delete data.external_comparison;clear(result);};
      check.onclick=async()=>{
        const file=input.files[0];
        if(!file){result.textContent="请先选择切片文件。";return;}
        check.disabled=input.disabled=true;
        result.textContent="正在核对模型、材料和每盘沉积层…";
        try{
          const output=await api("/api/delivery-compare?"+params({project,run,baseline:data.baseline}),{method:"POST",body:file});
          if(!current())return;
          clear(result);
          data.external_comparison=output;
          showPlates(result,output,"已核对 "+output.matched_faces+" 个三角面 · "+output.audit.inferred_layer_count+" 层");
          result.append(node("p","","外部文件仅供比较，不写入版本或制造回执。"));
        }catch(e){result.textContent=e.message;}
        finally{check.disabled=input.disabled=false;}
      };
      compare.append(node("p","","选择从本版涂色工程导出的单盘已切片 3MF，需保留原始网格和逐面配色。"),input,check,result);
      prep.append(compare);
    }
    if(diagnostic){
      prep.append(node("h3","","单色诊断切片"),node("strong","",diagnostic.audit.inferred_layer_count+" 层 · 约 "+Math.round(diagnostic.time_s/60)+" 分钟 · "+diagnostic.total_g+" g"));
      prep.append(node("p","","基础刀路已核对。估算不含多色换料，不计入制造验收。"));
      if(diagnostic.warning.length)prep.append(node("p","delivery-risk","切片器有警告，请查看报告。"));
    }else if(data.can_diagnose){
      const button=node("button","button","确认运行单色诊断切片");
      prep.append(button,node("p","","使用本地 Bambu Studio 试算 STL 副本，不打印，不生成制造回执。"));
      button.onclick=async()=>{
        button.disabled=true;button.textContent="正在切片并复核刀路…";
        try{
          await post("-diagnose",{confirmed:true,baseline:data.baseline});
          if(current())await loadDelivery();
        }catch(e){if(current()){button.disabled=false;button.textContent="重新试算";toast(e.message,true);}}
      };
    }else if(!profile&&screen){
      prep.append(node("p","","在工作空间 profiles/delivery 放入机型、工艺和耗材预设，并配置 Bambu Studio 后可试算。"));
    }else if(!screen&&!data.layout)prep.append(node("p","","本版沿用项目阶段中的制造分析和切片流程。"));
    else if(screen&&!profile?.executable)prep.append(node("p","","请配置本地 Bambu Studio。"));
    if(data.files.some(f=>/\.(stl|glb|3mf|step|obj)$/i.test(f.path)))renderTrials(body,data,post,current);
  }catch(e){if(current())body.textContent="核对失败 · "+e.message;}
}

function renderTrials(body,data,post,current){
  const fits={tight:"偏紧",loose:"偏松",fits:"符合预期",other:"其他问题"};
  const last=data.trials.at(-1);
  if(last){
    const d=last.input;
    body.append(node("h3","","最近一次试打 · "+fits[d.fit]),node("p","",d.printer+" · "+d.material+" · "+d.note),node("p","",last.advice));
    const estimate=last.estimate;
    if(estimate?.delta_g!=null||estimate?.delta_s!=null){
      const delta=[estimate.delta_g!=null?"耗材 "+estimate.delta_g+" g":"",estimate.delta_s!=null?"用时 "+estimate.delta_s+" 秒":""].filter(Boolean);
      body.append(node("p","","实测减单色估算 · "+delta.join(" · ")));
    }
    const gap=data.design?.goal.gap;
    if(last.id===state.dialogue.pending_id&&last.input.baseline===data.baseline&&!last.differences?.length&&
      ((d.fit==="tight"&&gap<=0.45)||(d.fit==="loose"&&gap>=0.25))){
      const propose=node("button","button primary","预览间隙调整计划");
      propose.onclick=()=>trialProposal(last.id);
      body.append(propose);
    }
  }
  const details=add(node("details","trial-details"),node("summary","","记录本版试打反馈"));
  const form=node("form","delivery-form");
  const select=node("select");select.name="fit";
  for(const [key,label] of Object.entries(fits))select.append(new Option(label,key));
  select.value="other";
  form.append(add(node("label"),"装配情况",select));
  for(const [key,name] of Object.entries({printer:"实际机型",material:"实际耗材",nozzle:"喷嘴 mm",layer:"层高 mm",grams:"实耗 g（选填）",time_min:"用时 min（选填）",gap_mm:"间隙 mm（选填）",note:"实际观察"})){
    const input=node("input");input.name=key;
    if(!["printer","material","note"].includes(key)){input.type="number";input.step="any";input.min="0";}
    input.required=!name.includes("选填");input.value=data.profile?.[key]??"";
    form.append(add(node("label",key==="note"?"wide":""),name,input));
  }
  const send=node("button","button primary","记录并发送给 Agent");
  const hint=node("p","wide","请核对实际设备与工艺。本次观察只关联当前版本，提交后会更新项目对话。");
  form.append(hint,send);body.append(add(details,form));
  let payload;
  form.oninput=()=>{payload=null;};
  form.onsubmit=async event=>{
    event.preventDefault();
    if(!current()||state.busy)return;
    const fields={};
    for(const [key,value] of new FormData(form))if(value!=="")fields[key]=form.elements[key].type==="number"?Number(value):value;
    payload??={...fields,request_id:newRequestId(),context_id:data.context_id,baseline:data.baseline};
    send.disabled=true;
    try{
      await post("-feedback",{feedback:payload});
      if(!current())return;
      await refreshSession();
      if(state.project===data.project&&state.session.active_run===data.run)await loadDelivery();
    }catch(e){hint.textContent=e.message;send.disabled=false;}
  };
}

function showPlates(host,result,title){
  host.append(node("h3","",title),node("p","",result.printer.printer_model+" · 约 "+Math.round(result.time_s/60)+" 分钟 · "+result.total_g.toFixed(2)+" g"));
  for(const [i,plate] of result.plates.entries()){
    const row=node("div","gear-key");
    row.append("盘 "+(i+1));
    for(const slot of plate.materials){
      const swatch=node("i");
      swatch.style.background=slot.color_hex;
      row.append(add(node("span"),swatch,"槽 "+slot.slot+" · "+slot.material+" "+slot.grams+" g"));
    }
    host.append(row);
  }
  if(result.warning.length)host.append(node("p","delivery-risk","切片器有警告，请查看报告。"));
  host.append(node("p","","按切片器记录估算，实际耗材槽位仍需核对。"));
}
