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
  if(guidedPaint()&&$("#delivery").getBoundingClientRect().bottom<=0)$("#delivery").scrollIntoView({block:"start"});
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
    if(gate.checks.delivery_binding)line("终审版本与工程回执","已匹配当前版本",true);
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
      if(screen.preparation){
        prep.append(node("strong","","几何初筛 · "+({one_piece:"建议一体打印",review:"需复核制造约束",split:"建议拆分"})[screen.preparation.action]));
        for(const reason of screen.preparation.reasons)prep.append(node("p","",reason));
      }
      if(screen.bed_mm)prep.append(node("p","","可用空间 "+screen.bed_mm.join(" × ")+" mm"));
      if(screen.wall_samples)prep.append(node("p","","对向距离最小采样值 "+screen.wall_proxy_mm+" mm，共 "+screen.wall_samples+" 个有效样本。尖角也会产生小值，需复核截面。"));
      if(screen.bridge_span_mm)prep.append(node("p","","最长桥接估计 "+screen.bridge_span_mm+" mm"));
      if(screen.orientations.length){
        const directions=add(node("details"),node("summary","","对比六个方向"));
        for(const o of screen.orientations){
          directions.append(node("p","",o.up+"　"+(o.eligible?"悬垂投影 "+o.projected_support_mm2.toFixed(1)+" mm² · 接触 "+o.contact_mm2.toFixed(1)+" mm²"+(o.across_layers?" · 层间受力":"")+(o.finish_down?" · 外观面朝下":""):o.fits?"接触不足":"超出平台")));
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
    const preview=(result,source,index)=>{
      for(const [plate,file] of result.audit.gcode_files.entries()){
        const button=node("button","button","逐层查看 · "+file.member.split("/").pop());
        const holder=node("div","path-preview");
        prep.append(button,holder);
        const loadPage=async(start)=>{
          if(button.disabled)return;
          button.disabled=true;
          holder.textContent="正在读取实际沉积路径…";
          try{
            const out=await post("-toolpath",{baseline:data.baseline,source,index,plate,start});
            if(!current())return;
            if(out.sha256!==result.audit.sliced_sha256)throw new Error("工程已改变，请重新核对。");
            const guide=source==="comparison"&&state.dialogue.text_kind==="mechanical"&&out.total<=out.page_size?
              async(layer,request_id)=>{
                await post("-risk",{risk:{baseline:data.baseline,context_id:data.context_id,index,layer,request_id,archive:out.sha256}});
                if(!current())return;
                await refreshSession();
                if(project===state.project&&state.session?.active_run===run){
                  await loadDelivery();
                  toast("已发送异常区域，等待 Agent 提出修订计划。");
                }
              }:null;
            drawToolpath(holder,out.layers,result.plates.filter(p=>p.member===file.member),out.start,out.total,guide);
            if(out.total>out.page_size){
              const controls=node("div");
              for(const [label,offset] of [["上一组",-out.page_size],["下一组",out.page_size]]){
                const next=node("button","button",label);
                next.disabled=start+offset<0||start+offset>=out.total;
                next.onclick=()=>loadPage(start+offset);
                controls.append(next);
              }
              holder.append(controls,node("p","","大型刀路按 20 层加载，风险跳转仅限本组。"));
            }
          }catch(e){if(current())holder.textContent=e.message;}
          finally{button.disabled=false;}
        };
        button.onclick=()=>holder.childElementCount?clear(holder):loadPage(0);
      }
    };
    if(data.body_filament){
      line("计划耗材",data.body_filament.material+" · "+data.body_filament.color_hex);
      if(gate.checks.plate_to_body)line("验收 STL、工程与切片网格","已核对",true);
      if(data.can_draft)productionDraft(prep,data,post,current);
    }
    for(const [index,slice] of data.slices.entries()){
      showPlates(prep,slice,"当前工程 · 切片预估");
      preview(slice,"production",index);
    }
    if(data.prepared){
      const report=data.prepared;
      prep.append(node("h3","","自动配置工程 · 仅供离线试算"));
      if(report.motion)prep.append(node("p","","源模型按 "+report.gap_mm+" mm 间隙复测 "+report.motion.samples+" 个角度，碰撞 "+report.motion.collisions+" 次。层高对实物间隙的影响待验证。"));
      for(const [index,row] of report.rounds.entries()){
        const cost=row.color_cost;
        showPlates(prep,row,"方案 "+(index+1)+" · 层高 "+row.layer_mm+" mm · "+(row.support?"开启支撑":"关闭支撑"));
        if(cost)prep.append(node("p","",(index===report.lowest_changes?"优先核对 · ":"")+"工具切换 "+cost.changes+" 次 · 冲刷矩阵估值 "+(cost.matrix_mm3==null?"未知":cost.matrix_mm3+" mm³")+" · "+row.matched_faces+" 面配色已核对"));
        const link=node("a","button","下载诊断工程 "+(index+1));
        link.href="/api/delivery-prepared?"+params({project,run,baseline:data.baseline,index,digest:row.audit.sliced_sha256});
        prep.append(link);
        preview(row,"prepared",index);
      }
      prep.append(node("p","delivery-risk","诊断工程由本地切片器估算，未取得制造回执。请勿直接下发打印。"));
    }else if(data.prepare_mode){
      const colors=data.prepare_mode==="colors";
      const button=node("button","button primary",colors?"确认生成两轮多色候选":"确认生成分盘工程");
      prep.append(node("p","",colors?"沿用零件颜色，调整层高并复测源模型运动和逐面配色。":"按当前排盘生成工程，逐盘核对对象和沉积层。"),button);
      button.onclick=async()=>{
        button.disabled=true;button.textContent="正在生成工程并核对刀路…";
        try{
          await post("-prepare",{confirmed:true,baseline:data.baseline});
          if(current())await loadDelivery();
        }catch(e){if(current()){button.disabled=false;button.textContent="重新生成诊断工程";toast(e.message,true);}}
      };
    }
    if(data.risk_recheck)showRecheck(prep,data.risk_recheck);
    const latest=state.dialogue.messages.at(-1);
    if(latest?.slice_risk?.run===run&&latest.id===state.dialogue.pending_id)
      prep.append(node("p","support-access","已将第 "+latest.slice_risk.input.layer+" 层的异常区域交给 Agent，待核对修订计划。"));
    if(data.comparison){
      prep.append(node("h3","","两轮单色试算 · 不计入制造验收"),node("p","",data.comparison.reason));
      for(const [index,row] of data.comparison.rounds.entries()){
        const name=({grid:"网格",gyroid:"螺旋体"})[row.pattern]||row.pattern;
        prep.append(node("p","",(index===data.comparison.selected?"优先核对 · ":"")+name+" · "+row.time_s+" 秒 · "+row.total_g+" g · "+row.audit.inferred_layer_count+" 层 · "+row.warning.length+" 条警告"));
        for(const plate of row.plates)showSupport(prep,plate);
        showDecision(prep,row);
        preview(row,"comparison",index);
      }
    }else if(data.can_diagnose){
      const compare=node("button","button primary","确认运行两轮单色试算");
      prep.append(node("p","","保持朝向和层高，对比原填充与螺旋体或网格。保存两个诊断工程，不打印。"),compare);
      compare.onclick=async()=>{
        compare.disabled=true;compare.textContent="正在切片并回读两个工程…";
        try{
          await post("-optimize",{confirmed:true,baseline:data.baseline});
          if(current())await loadDelivery();
        }catch(e){if(current()){compare.disabled=false;compare.textContent="重新试算两轮";toast(e.message,true);}}
      };
    }

    if(design?.samples){
      const compare=add(node("details"),node("summary","","核对外部多色切片"));
      const input=node("input"),check=node("button","button","核对本版配色与刀路"),result=node("div");
      input.type="file";input.multiple=true;input.accept=".3mf";input.setAttribute("aria-label","已切片的多色工程");
      input.onchange=()=>{delete data.external_comparison;clear(result);};
      check.onclick=async()=>{
        const files=Array.from(input.files);
        if(!files.length||files.length>2){result.textContent="请选择一至两个切片文件。";return;}
        check.disabled=input.disabled=true;
        delete data.external_comparison;
        result.textContent="正在核对模型、材料和每盘沉积层…";
        try{
          const outputs=[];
          for(const file of files){
            const output=await api("/api/delivery-compare?"+params({project,run,baseline:data.baseline}),{method:"POST",body:file});
            if(!current())return;
            outputs.push(output);
          }
          clear(result);
          data.external_comparison=outputs.length===1?outputs[0]:outputs;
          for(const [i,output] of outputs.entries()){
            const cost=output.color_cost;
            showPlates(result,output,files[i].name+" · "+output.layer_mm+" mm · 已核对 "+output.matched_faces+" 个三角面 · "+output.audit.inferred_layer_count+" 层");
            result.append(node("p","","沉积工具切换 "+cost.changes+" 次 · 冲刷矩阵估值 "+(cost.matrix_mm3===null?"未知":cost.matrix_mm3+" mm³")));
            const button=node("button","button","查看多色刀路"),holder=node("div","path-preview");
            result.append(button,holder);
            button.onclick=async()=>{
              if(holder.childElementCount){clear(holder);return;}
              button.disabled=true;
              try{
                const response=await api("/api/delivery-compare?"+params({project,run,baseline:data.baseline,preview:"1"}),{method:"POST",body:files[i]});
                if(current()&&response.audit.sliced_sha256===output.audit.sliced_sha256)drawToolpath(holder,response.layers,output.plates);
              }catch(e){holder.textContent=e.message;}
              finally{button.disabled=false;}
            };
          }
          result.append(node("p","","矩阵估值按槽位顺序计算，实际 AMS 映射、冲刷量和层高对间隙的影响仍需核对。外部工程仅供比较，不写入版本或制造回执。"));
        }catch(e){result.textContent=e.message;}
        finally{check.disabled=input.disabled=false;}
      };
      compare.append(node("p","","选择一至两个从本版涂色工程导出的单盘已切片 3MF，需保留原始网格和逐面配色。"),input,check,result);
      prep.append(compare);
    }
    if(diagnostic){
      prep.append(node("h3","","单色诊断切片"),node("strong","",diagnostic.audit.inferred_layer_count+" 层 · 约 "+Math.round(diagnostic.time_s/60)+" 分钟 · "+diagnostic.total_g+" g"));
      prep.append(node("p","","基础刀路已核对。估算不含多色换料，不计入制造验收。"));
      for(const plate of diagnostic.plates)showSupport(prep,plate);
      showDecision(prep,diagnostic);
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

function productionDraft(host,data,post,current){
  const start=node("button","button primary","确认生成单件工程草稿");
  const panel=node("div","support-access");
  host.append(node("h3","","正式制造工程"),node("p","","使用已验收模型和当前设备预设，生成未切片的 3MF 和回执草稿。不会自动审批或打印。"),start,panel);
  start.onclick=async()=>{
    start.disabled=true;panel.textContent="正在生成工程并核对网格…";
    try{
      const {receipt,project_base64}=await post("-production-draft",{baseline:data.baseline,confirmed:true});
      if(!current())return;
      const file=new File([Uint8Array.from(atob(project_base64),c=>c.charCodeAt(0))],"model.3mf");
      const download=node("button","button","下载 model.3mf 核对");
      download.onclick=()=>{
        const a=node("a");a.download=file.name;a.href=URL.createObjectURL(file);a.click();
        setTimeout(()=>URL.revokeObjectURL(a.href),1000);
      };
      const note=node("textarea"),save=node("button","button primary","导入工程和核对记录，等待审批");
      note.placeholder="在 Bambu Studio 核对外形、朝向、尺寸和耗材后，填写实际观察。";
      note.setAttribute("aria-label","工程核对记录");
      note.rows=3;note.style.width="100%";
      save.disabled=true;note.oninput=()=>{save.disabled=!note.value.trim();};
      const part=receipt.parts[0],slot=receipt.filament_slots[0];
      clear(panel);
      panel.append(node("strong","",receipt.profile.printer_model+" · "+receipt.profile.print_settings_id),
        node("p","","第 "+part.plate+" 盘 · "+part.object_name+" · 槽位 "+part.slot+" · "+slot.material+" "+slot.color_hex),
        download,note,save);
      save.onclick=async()=>{
        if(!current()||state.busy||!note.value.trim())return;
        if(!window.confirm("确认导入本次生成的工程和实际核对记录？导入后仍需单独审批。"))return;
        save.disabled=note.disabled=true;
        try{
          const form=new FormData();
          form.append("project",data.project);form.append("run",data.run);form.append("stage","package");
          form.append("files",file);
          form.append("files",new Blob([JSON.stringify({...receipt,assembly_review:note.value.trim()})],{type:"application/json"}),"package-receipt.json");
          await api("/api/import",{method:"POST",body:form});
          if(current())await refreshSession();
        }catch(e){save.disabled=note.disabled=false;toast(e.message,true);}
      };
    }catch(e){if(current()){panel.textContent=e.message;start.disabled=false;}}
  };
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

function showSupport(host,plate){
  const access=plate.support_access;
  if(!access)return;
  const labels={unknown:"证据不足",none:"未生成支撑",straight_exit:"有候选退出方向",enclosed:"封闭腔困料风险",restricted:"需复核拆除方式"};
  const tag=plate.member?.match(/plate_(\d+)\.gcode$/)?.[1]||1;
  const risk=!["none","straight_exit"].includes(access.status);
  const section=node("div",risk?"delivery-risk support-access":"support-access");
  const directions=access.directions.length?" · "+access.directions.join("、"):"";
  section.append(node("strong","","盘 "+tag+" · "+labels[access.status]+directions),node("p","",access.reason));
  if(access.z_mm){
    section.append(node("p","","支撑 Z "+access.z_mm.join("–")+" mm · "+access.support_segments+" 段 · 网格 "+access.pitch_mm+" mm"));
  }
  host.append(section);
}
function showDecision(host,row){
  const decision=row.preparation;
  if(!decision)return;
  const label=({one_piece:"建议一体试打",split:"建议拆分",review:"需要复核"})[decision.action];
  host.append(node("strong","","切片后判断 · "+label));
  for(const reason of decision.reasons)host.append(node("p","",reason));
}

function showPlates(host,result,title){
  host.append(node("h3","",title),node("p","",result.printer.printer_model+" · 约 "+Math.round(result.time_s/60)+" 分钟 · "+result.total_g.toFixed(2)+" g"));
  for(const [i,plate] of result.plates.entries()){
    const row=node("div","gear-key");
    const plateNumber=plate.member?.match(/plate_(\d+)\.gcode$/)?.[1]||i+1;
    row.append("盘 "+plateNumber+(plate.objects?" · "+plate.objects.join("、"):""));
    for(const slot of plate.materials){
      const swatch=node("i");
      swatch.style.background=slot.color_hex;
      row.append(add(node("span"),swatch,"槽 "+slot.slot+" · "+slot.material+" "+slot.grams+" g"));
    }
    host.append(row);
    showSupport(host,plate);
  }
  showDecision(host,result);
  if(result.warning.length)host.append(node("p","delivery-risk","切片器有警告，请查看报告。"));
  host.append(node("p","","按切片器记录估算，实际耗材槽位仍需核对。"));
}

function showRecheck(host,report){
  const {source,status,after}=report,before=source.before;
  const section=add(node("div","support-access recheck"),node("h3","","修订后同区复测"),
    node("p","","原版 "+source.run+" · 第 "+source.input.layer+" 层 · "+source.pattern+" · "+source.up+" 朝上"),
    node("p","","模型 XYZ "+source.region_mm.map(p=>p.join(", ")).join(" 至 ")+" mm"));
  if(status==="measured"){
    section.append(node("strong","","区域桥接或悬垂 "+before.risk+" → "+after.risk+" 段"),
      node("p","","区域风险长度 "+before.risk_mm+" → "+after.risk_mm+" mm · 区域支撑 "+before.support+" → "+after.support+" 段"),
      node("p","","整盘桥接或悬垂 "+before.plate_risk+" → "+after.plate_risk+" 段"),
      node("p","",after.risk?"该区域仍有风险标注，请逐层复核。":"该区域未再检出风险标注，请核对其他位置与实物。"));
  }else section.append(node("p","delivery-risk",status==="pending"?"请确认运行两轮单色试算，按原工艺复测。":"暂无法比较 · "+report.reason));
  host.append(section);
}

function drawToolpath(host,layers,plates,start=0,total=layers.length,guide=null){
  clear(host);
  const canvas=node("canvas"),slider=node("input"),label=node("strong"),info=node("p");
  const jump=node("button","button","下一个桥接或悬垂层");
  const legend=node("p","","蓝色为模型，绿色为支撑，橙色为桥接或悬垂，紫色为冲刷或擦拭。按切片注释分类，圆弧以弦显示。");
  canvas.width=800;canvas.height=490;
  slider.type="range";slider.min=1;slider.max=layers.length;slider.value=1;
  slider.setAttribute("aria-label","沉积层");
  const c=canvas.getContext("2d");
  let left=Infinity,right=-Infinity,bottom=Infinity,top=-Infinity;
  const risks=[];
  for(const [i,row] of layers.entries()){
    if(row.segments.some(s=>["bridge","overhang"].includes(s[5])))risks.push(i+1);
    for(const [x,y,u,v] of row.segments){
      left=Math.min(left,x,u);right=Math.max(right,x,u);bottom=Math.min(bottom,y,v);top=Math.max(top,y,v);
    }
  }
  const scale=Math.min(752/Math.max(1,right-left),442/Math.max(1,top-bottom));
  const X=x=>400+(x-(left+right)/2)*scale,Y=y=>245-(y-(bottom+top)/2)*scale;
  const colors={support:"#13825f",bridge:"#ed7218",overhang:"#ed7218",flush:"#8540bd",wipe:"#8540bd"};
  const materials=plates.flatMap(p=>p.materials);
  function paint(){
    const row=layers[+slider.value-1],tools=new Set();
    c.fillStyle="#f5f8fb";c.fillRect(0,0,800,490);
    c.lineWidth=1.6;
    let changes=0,last=null,support=0,risk=0;
    for(const [x,y,u,v,t,k] of row.segments){
      tools.add(t);
      if(last!==null&&last!==t)changes++;
      last=t;
      if(k==="support")support++;
      if(k==="bridge"||k==="overhang")risk++;
      c.strokeStyle=colors[k]||(materials.length>1&&materials.find(m=>m.slot===t+1)?.color_hex)||"#2063ad";
      c.beginPath();c.moveTo(X(x),Y(y));c.lineTo(X(u),Y(v));c.stroke();
    }
    label.textContent="第 "+(start+Number(slider.value))+" / "+total+" 层 · Z "+row.z+" mm";
    info.textContent="工具 "+[...tools].map(t=>"T"+t).join("、")+" · 层内切换 "+changes+" 次 · 支撑 "+support+" 段 · 桥接或悬垂 "+risk+" 段";
    send.hidden=hint.hidden=!guide||!row.region_mm;
    hint.textContent="仅提交该层全部橙色路径的模型范围。修订和复切需分别确认。";
    if(row.region_mm)info.textContent+=" · 模型 XYZ 范围 "+row.region_mm.map(p=>p.join(", ")).join(" 至 ")+" mm";
    if(materials.length>1)legend.textContent="模型按工程槽位示色，实际 AMS 映射待核对。绿色支撑，橙色桥接或悬垂，紫色冲刷或擦拭。圆弧以弦显示。";
  }
  const send=node("button","button","将本层异常交给 Agent 修订"),hint=node("p");
  const requests=new Map();
  send.onclick=async()=>{
    const layer=start+Number(slider.value);
    if(!requests.has(layer))requests.set(layer,newRequestId());
    send.disabled=slider.disabled=jump.disabled=true;
    hint.textContent="正在核对原版刀路与模型区域…";
    try{await guide(layer,requests.get(layer));}
    catch(e){hint.textContent=e.message;send.disabled=slider.disabled=jump.disabled=false;}
  };
  jump.disabled=!risks.length;
  jump.onclick=()=>{slider.value=risks.find(n=>n>+slider.value)||risks[0];paint();};
  slider.oninput=paint;
  host.append(label,canvas,slider,info,jump,legend,send,hint);paint();
}
