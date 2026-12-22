// Trial inputs stay in this dialog. The server rechecks the Run on each calculation.
function trialDownload(name,text){
  const titles={"trial.json":"下载空白试打表","measured.json":"下载实测表","comparison.json":"下载偏差报告"};
  const link=node("a","button",titles[name]);
  link.download=name;
  link.href=URL.createObjectURL(new Blob([text],{type:"application/json"}));
  return link;
}

function trialRows(report){
  const labels=[["total_g","总耗材 (g)"],["time_s","耗时 (秒)"],["material_cost","材料费 ("+report.currency+")"]];
  const rows=[];
  for(const item of [...report.parts,{...report.totals,name:"合计"}]){
    for(const [key,title] of labels)rows.push([item.name,title,item[key]]);
  }
  if(report.clearance)rows.push(["销孔","单边间隙 (mm)",report.clearance.radial_gap_mm],
    ["销孔","端部间隙 (mm)",report.clearance.end_gap_mm]);
  return rows;
}

function trialReport(report){
  const table=node("table","cad-table");
  const header=node("tr");
  for(const title of ["部件","指标","预估 / 设计","实测","偏差"])header.append(node("th","",title));
  table.append(header);
  for(const [part,title,values] of trialRows(report)){
    const row=node("tr");
    for(const value of [part,title,values.estimated,values.measured,values.delta]){
      row.append(node("td","",typeof value==="number"?Number(value.toFixed(3)):value));
    }
    table.append(row);
  }
  return add(node("div","trial-results"),table);
}

function trialFields(form,sheet){
  function field(group,label,object,key,options){
    const number=object[key]===null&&!options;
    const input=node(options?"select":"input");
    if(options){
      input.append(new Option("请选择",""));
      for(const [value,title] of options)input.append(new Option(title,value));
    }else if(number){
      input.type="number";input.step="any";input.min="0";
    }else input.type="text";
    input.required=key!=="note";
    input.oninput=()=>{
      input.setCustomValidity(number&&input.valueAsNumber<=0?"请输入正数":"");
      object[key]=number?(input.value?input.valueAsNumber:null):input.value;
    };
    group.append(add(node("label"),node("span","",label),input));
  }
  function section(title){
    const group=node("fieldset");
    group.append(node("legend","",title));form.append(group);
    return group;
  }
  const presets=Object.values(sheet.presets).map(p=>p.name).filter(Boolean).join(" · ");
  form.append(node("small","",presets));
  const names={bed_mm:"平台尺寸",nozzle_mm:"喷嘴",density_g_cm3:"密度",material:"材料"};
  for(const [key,pair] of Object.entries(sheet.profile_differences)){
    const show=value=>Array.isArray(value)?value.join(" × "):value??"未知";
    form.append(node("p","hint warning",`${names[key]||key}不一致，方案为 ${show(pair.plan)}，切片预设为 ${show(pair.preset)}。请核对试打设置。`));
  }
  for(const part of sheet.parts){
    const group=section(part.name);
    field(group,"实际打印方向",part,"choice",Object.entries(part.choices).map(([key,item])=>
      [key,`${key==="baseline"?"原方向":"推荐方向"} ${item.up} · ${item.total_g.toFixed(2)} g · ${Math.round(item.time_s)} 秒`]));
    field(group,"实耗 (g)",part,"total_g");
    field(group,"用时 (秒)",part,"time_s");
  }
  if(sheet.joint){
    const group=section("销孔实测 (mm)");
    group.className="trial-joint";
    for(const [key,title] of Object.entries({pin_diameter_mm:"销直径",hole_diameter_mm:"孔直径",pin_length_mm:"销长",hole_depth_mm:"孔深"}))
      field(group,title,sheet.joint,key);
  }
  const check=section("装配观察");
  field(check,"配合情况",sheet,"fit",[["fits","合适"],["too_tight","过紧"],["too_loose","过松"],["cannot_assemble","无法装配"]]);
  field(check,"记录人",sheet,"operator");
  field(check,"备注（选填）",sheet,"note");
}

function openTrial(project,run){
  const dialog=node("dialog","document-dialog trial-dialog");
  const close=node("button","button","关闭");
  close.onclick=()=>dialog.close();
  const picker=node("input");
  picker.type="file";picker.accept=".json";
  const body=node("div","form-grid"),status=node("div","muted"),form=node("form","form-grid"),result=node("div","form-grid");
  dialog.append(add(node("header"),node("strong","","试打记录与偏差分析"),close),body);
  body.append(node("small","",project+" · "+run),
    node("p","hint","选择当前版本由 fdm assembly --estimate 生成的 JSON 文件。数据仅在本机处理。关闭前请下载记录，试打结果不会改变设计审批。"),
    add(node("label","field"),node("span","","切片估算文件"),picker),status,form,result);
  const release=box=>{
    for(const link of box.querySelectorAll("a[download]"))URL.revokeObjectURL(link.href);
    clear(box);
  };
  dialog.onclose=()=>{release(body);dialog.remove();};
  document.body.append(dialog);dialog.showModal();
  let revision=0;
  picker.onchange=async()=>{
    const id=++revision,file=picker.files[0];
    release(form);release(result);form.onsubmit=null;status.textContent="";
    if(!file)return;
    status.textContent="正在核对版本和零件…";
    try{
      if(file.size>512*1024)throw new Error("估算文件不能超过 512 KiB");
      const estimates=new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer());
      const request=measurements=>api("/api/assembly-trial",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({project,run,estimates,measurements})});
      const sheet=await request();
      if(id!==revision||!dialog.open)return;
      status.textContent="";
      trialFields(form,sheet);
      const submit=node("button","button primary","计算偏差");
      form.append(add(node("div","paint-line"),submit,trialDownload("trial.json",JSON.stringify(sheet,null,2))));
      let edit=0;
      form.oninput=()=>{edit++;release(result);};
      form.onsubmit=async event=>{
        event.preventDefault();
        const snapshot=edit,measurements=JSON.stringify(sheet,null,2);
        const current=()=>dialog.open&&id===revision&&snapshot===edit;
        release(result);submit.disabled=true;result.append(node("p","hint","正在复核零件并计算偏差…"));
        try{
          const report=await request(measurements);
          if(!current())return;
          clear(result).append(node("strong","","偏差 = 实测 − 预估或设计值"),trialReport(report),
            node("p","hint","仅计算材料成本，配合情况由记录人填写。请一并保留原始估算文件。"),
            add(node("div","paint-line"),trialDownload("measured.json",measurements),
              trialDownload("comparison.json",JSON.stringify(report,null,2))));
          result.scrollIntoView({block:"nearest"});
        }catch(e){if(current())clear(result).append(node("p","hint error","无法计算偏差："+e.message));}
        finally{submit.disabled=false;}
      };
    }catch(e){if(id===revision&&dialog.open)status.textContent="无法读取估算，请核对版本和文件。"+e.message;}
  };
}
