"use strict";

// One persistent viewport per source. Stage detail viewers have independent lifetimes.
const studio = (() => {
  let current=null;
  const button=(label,fn,style="button")=>{
    const b=node("button",style,label);
    b.type="button";b.onclick=fn;return b;
  };
  const post=(path,data)=>api(path,{method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify({project:state.project,...data})});
  const bytes=encoded=>Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));
  const sorted=faces=>Array.from(faces).sort((a,b)=>a-b);
  const binding=()=>JSON.stringify(state.dialogue?.binding);
  // Keep the original forms and their event handlers alive across tab changes.
  function editMode(parameters){
    const active=parameters&&!$("#editParameters").hidden&&!$("#editParameters").disabled;
    $("#parameterPanel").hidden=!active;
    $("#studioChat").hidden=active;
    $("#editMessage").setAttribute("aria-pressed",String(!active));
    $("#editParameters").setAttribute("aria-pressed",String(active));
  }
  function dock(){
    const kind=state.dialogue.text_kind;
    const cad=kind==="engineering",design=["planetary","organizer","mechanical"].includes(kind);
    placeTaskControl("cadNotice",cad?$("#parameterPanel"):null);
    placeTaskControl("harness",design?$("#parameterPanel"):null);
    $("#editParameters").hidden=!(cad||design);
    $("#editParameters").textContent=kind==="mechanical"?"装配计划":cad?"核对尺寸":kind==="organizer"?"尺寸与分格":"齿轮参数";
    $("#editMessage").onclick=()=>editMode(false);
    $("#editParameters").onclick=()=>{
      editMode(true);
      if(kind==="organizer"||kind==="planetary")$("#boxPlan details").open=true;
    };
    $("#studioChat").append($(".dialogue"));
    editMode(false);
  }
  function close(){
    const old=current;
    if(!old)return;
    current=null;
    placeTaskControl("studioTools",null);
    placeTaskControl("studioInfo",null);
    old?.original?.dispose();
    old?.controller?.dispose();
    if(old?.url)URL.revokeObjectURL(old.url);
    for(const id of ["studioPlan","studioTools","studioViewport","studioInfo","studioAttachment","studioProposal"])clear($("#"+id));
    delete $("#studioPlan").dataset.key;
    $("#studio").hidden=true;
    $("#studioDesign").hidden=true;
    for(const id of ["cadNotice","harness"])placeTaskControl(id,null);
    $("#editHint").hidden=true;
    $("#studioChat").classList.remove("reviewing");
    $(".work-grid").append($(".dialogue"));
    $("#messageText").placeholder="描述修改范围和需要保留的部分";
    $("#messageForm button").textContent="记录需求";
  }
  function refresh(){
    const run=state.session.active_run;
    const toggle=$("#paintStudioToggle");
    toggle.hidden=true;
    const paths=state.session.progress?.stages?.flatMap(s=>s.artifacts||[])||[];
    const source=["cad/preview.glb","recolor/model.3mf","source/source.3mf","generate/source.glb"]
      .map(p=>paths.find(f=>f.path===p)).find(Boolean);
    if(!source||!run||!state.dialogue?.context_id){close();return;}
    if(source.path==="source/source.3mf"&&nativeRecolor()){
      const row=state.session.progress.stages.find(s=>s.id==="source");
      if(row?.status!=="approved"){close();return;}
      const check=recolorSourceCheck(source);
      if(check.status!=="ready"||!check.info.whole_paint||check.info.faces>300000){close();return;}
    }
    if(guidedPaint()||(nativeRecolor()&&state.focus==="color-plan")){
      const open=state.drafts.paintStudioSource===source.sha256;
      toggle.hidden=false;toggle.setAttribute("aria-expanded",String(open));
      toggle.textContent=open?"收起模型上的项目对话":"展开模型上的项目对话";
      toggle.onclick=()=>{state.drafts.paintStudioSource=open?null:source.sha256;refresh();};
      if(!open){close();return;}
    }
    const key=JSON.stringify([state.directoryKey,state.project,run,source.sha256]);
    if(current?.key!==key){
      close();
      const s=current={key,run,project:state.project,faces:new Set(),protected:new Set(),undo:[],mode:"orbit",binding:binding()};
      $("#editParameters").disabled=false;
      $("#editMessage").textContent="描述与选区";
      $("#studio").hidden=false;
      dock();
      $("#studioInfo").textContent="正在准备可选模型…";
      load(s).catch(e=>{if(s===current)$("#studioInfo").textContent=e.message;});
    }else if(current.ready){
      const s=current;
      if(s.binding!==binding()){
        if(s.faces.size||s.proposal)toast("版本已更新，已清除旧选区。请重新核对。",true);
        s.faces.clear();s.protected.clear();s.first=null;s.undo=[];s.binding=binding();reset(s);update(s);
      }else if(s.proposal&&s.token!==state.dialogue.context_id){reset(s);update(s);}
    }
    designOverview();
    showPlan();
  }
  function designOverview(){
    const box=clear($("#studioDesign")),data=state.session;
    box.hidden=false;
    box.append(node("strong","","设计进度"));
    for(const g of state.groups){
      const line=node("div",g.active?"active":"",(g.done?"✓  ":g.active?"●  ":"○  ")+g.name);
      box.append(line);
    }
    if(data.cad||state.dialogue.brief){
      add(box,node("strong","","当前尺寸与需求"),node("p","",data.cad?cadSummary(data.cad):short(state.dialogue.brief,95)));
    }
    if(data.spatial_edit){
      const edit=data.spatial_edit;
      add(box,node("strong","",edit.verified?"上次修改":"修改尚未复核"),node("p","",edit.summary));
    }
    box.append(node("strong","","最近版本"));
    for(const run of data.runs.slice(0,4)){
      const active=data.active_run===run.id;
      const b=button((active?"●  ":"○  ")+run.id.slice(-8)+" · "+(versionStates[run.status]||run.status),
        ()=>selectExistingRun(run.id),"studio-run");
      b.disabled=active;b.title=run.id;box.append(b);
    }
  }
  function comparison(report){
    if(!report)return "";
    const dims=values=>values.join(" × ");
    const changes=report.moved==null?"拓扑重建，按版本切换":
      "位置变化 "+report.moved+" 面 · 改色 "+report.painted+" 面";
    const scan=report.screening;
    const risk=scan?" · 实体 "+scan.before.bodies+" → "+scan.after.bodies+" · Y 向上、"+scan.angle+
      "° 悬垂初筛（不含底面）"+scan.before.downward_percent+"% → "+scan.after.downward_percent+"%"+
      (scan.after.support_risk?"，超过阈值，请复核支撑":""):"";
    return "包围盒 XYZ · "+dims(report.before)+" → "+dims(report.after)+" "+report.units+
      " · "+report.faces.join(" → ")+" 面 · "+changes+
      (report.protected?" · 已核对 "+report.protected+" 个指定保护面":"")+risk;
  }
  function mountedSize(s){
    const base=s.meta?.mount;
    return base?"本版孔距 "+base.pitch_mm+" mm · 孔径 "+base.diameter_mm+" mm":"";
  }
  function showPlan(){
    if(!current?.meta)return;
    const panel=$("#studioPlan"),data=state.session,next=data.next||{},edit=data.spatial_edit;
    const rows=data.progress?.stages||[],last=state.dialogue.messages.at(-1);
    const key=JSON.stringify([current.key,current.meta?.id,current.attempts,last?.id,next,edit,rows.map(r=>[r.status,r.error])]);
    if(panel.dataset.key===key)return;
    panel.dataset.key=key;
    const open=panel.querySelector("details")?.open;
    clear(panel);
    const record=node("details"),summary=node("summary","","执行记录");
    record.open=!!open;record.append(summary);
    for(const line of current.attempts||[])record.append(node("p","",line));
    if(edit){
      record.append(node("p","",(edit.tool||edit.kind)+" · "+edit.summary));
      if(edit.comparison)record.append(node("p","",comparison(edit.comparison)));
    }
    for(const row of rows){
      record.append(node("p","",meta(row.id).name+" · "+(versionStates[row.status]||row.status)+(row.error?" · "+row.error:"")));
    }
    const active=last?.selection&&JSON.stringify(last.binding)===binding();
    const review=rows.find(row=>row.id===next.stage)?.status==="awaiting_review";
    const text=active?"未应用到本版 · "+short(last.text,95):"下一步 · "+(review?"等待人工验收":actionLabel(next.action))+(next.stage?" · "+meta(next.stage).name:"");
    panel.append(node("strong","",[mountedSize(current),text].filter(Boolean).join(" ｜ ")));
    if(review&&next.stage==="generate"&&current.meta?.path==="generate/source.glb"){
      panel.append(button("验收本版",()=>openReview(current,rows.find(r=>r.id===next.stage)),"button primary"));
    }else if(state.focus&&!guidedPaint()){
      panel.append(button("查看当前步骤",()=>{
        showStep(state.focus);
        const inspector=$("#stageInspector");
        inspector.tabIndex=-1;
        inspector.focus({preventScroll:true});
        inspector.scrollIntoView({block:"start"});
      },"button primary"));
    }
    if(edit)panel.append(button("回到上版",()=>selectExistingRun(edit.parent)));
    panel.append(record);
    if(!current.selectionLabel)return;
    const help=node("details");
    help.append(node("summary","","如何指导修改"));
    help.append(node("p","","先圈选需保留的部分，点击「设为保护区」，再选择要修改的区域。蓝色为保护区，橙色为修改区。"));
    const model=current.meta;
    const hint=model?.mount?"选择左孔壁或右孔壁，输入「孔距改为80毫米」或「孔径改为4毫米」。两孔对称联动，确认计划后复核连接与保护区。":model?.parts?"选择齿轮后按整件改色，重新生成设计计划。":model?.colors?"选中区域并点击下方色块，再发送需求。":
      model?.kind==="cad"?"选择一端内壁，例如「直径增加0.3毫米」。外径也会改变。":
      "手动导入的等厚板可选择顶面，例如「每单位1毫米，顶部加厚1毫米，开两个直径4毫米的通孔，孔距60毫米」。无材质整件可启用连通零件，选中后说明单位、移动方向和距离。";
    help.append(node("p","",hint));panel.append(help);
  }
  function openReview(s,row){
    if(!s?.ready||state.busy||runningJob())return;
    if(s.proposal)return toast("请先退出对比或修改预览，再验收当前模型",true);
    if($("#messageText").value.trim())return toast("请先核对未发送的要求",true);
    const edit=state.session.spatial_edit;
    const artifact=row.artifacts.find(a=>a.path===s.meta.path);
    if(!artifact||artifact.sha256!==s.meta.source||artifact.valid===false||s.binding!==binding()||
      state.session.active_run!==s.run||state.focus!==row.id||row.status!=="awaiting_review")
      return toast("版本或模型已变化，请刷新后核对",true);
    editMode(false);
    const box=clear($("#studioProposal"));
    s.proposal={review:true};s.token=state.dialogue.context_id;update(s);
    add(box,node("strong","","模型验收 · "+s.run.slice(-8)),node("p","hint","交互视图用于定位，材质与纹理请同时查看原文件。"));
    if(s.meta.mount)box.append(node("p","",mountedSize(s)));
    const latest=state.dialogue.messages.at(-1);
    if(latest&&JSON.stringify(latest.binding)===binding()){
      box.append(node("p","hint warning","当前模型尚未应用本版对话中的新要求或其他候选。请核对版本后再确认。"));
    }
    if(edit){
      add(box,node("p","",edit.summary),node("p","",comparison(edit.comparison)));
      if(!edit.verified)box.append(node("p","hint","本次修改未完成复核，请先查看执行记录。"));
    }
    const back=()=>{reset(s);update(s);};
    if(!edit||edit.verified)renderApproveForm(box,row,stageConfig(row.id),true);
    add(box,button("继续指导",()=>{back();$("#messageText").focus();}),
      button("查看原文件",()=>{back();showStep(row.id);$("#stageDetails").scrollIntoView({block:"start"});}));
    box.scrollIntoView({block:"nearest"});
  }
  async function load(s){
    const result=await api("/api/spatial-model?"+params({project:s.project,run:s.run}));
    if(s!==current)return;
    const raw=bytes(result.glb);
    delete result.glb;
    s.meta=result;
    s.selectionLabel=selectionTool(result,stageConfig("generate")?.kind,state.session.agent_design);
    showPlan();
    await ensureViewerLib();
    if(s!==current)return;
    s.url=URL.createObjectURL(new Blob([raw],{type:"model/gltf-binary"}));
    s.controller=window.FdmViewer.mount($("#studioViewport"),{models:[{url:s.url,label:"交互模型"}],
      interact:env=>install(s,env)});
  }
  function install(s,env){
    if(current!==s)return;
    const {group,canvas,stage,camera,controls,THREE}=env;
    const meshes=[];
    group.traverse(o=>{if(o.isMesh)meshes.push(o);});
    const mesh=meshes[0],geometry=mesh?.geometry;
    if(meshes.length!==1||geometry.index||geometry.attributes.color.count!==s.meta.count*3)
      throw new Error("交互预览的面序无法核对");
    const original=geometry.clone();
    s.original=original;
    s.mesh=mesh;
    s.env=env;
    s.ready=true;
    const overlay=new THREE.Mesh(new THREE.BufferGeometry(),new THREE.MeshBasicMaterial({
      color:0xff933d,side:THREE.DoubleSide,polygonOffset:true,polygonOffsetFactor:-2,polygonOffsetUnits:-2,
      transparent:true,opacity:.8,depthWrite:false}));
    overlay.frustumCulled=false;
    mesh.add(overlay);
    s.overlay=overlay;
    const guard=new THREE.Mesh(new THREE.BufferGeometry(),overlay.material.clone());
    guard.material.color.set(0x2780ff);guard.frustumCulled=false;
    mesh.add(guard);s.guard=guard;
    const bar=$("#studioTools");
    const cad=s.meta.kind==="cad";
    placeTaskControl("studioTools",env.toolbar);
    placeTaskControl("studioInfo",env.toolbar.parentElement);
    const useMode=mode=>{
      s.mode=mode;
      s.first=null;
      update(s);
    };
    s.pick=button(s.selectionLabel||"",()=>useMode(["orbit","measure"].includes(s.mode)?"point":"orbit"));
    s.pick.setAttribute("aria-controls","studioTools");
    if(s.selectionLabel)env.tools.append(s.pick);
    s.measure=button("测距",()=>useMode(s.mode==="measure"?"orbit":"measure"));
    env.tools.append(s.measure);
    const shortcuts=cad||s.meta.part_ranges||s.meta.hole_faces;
    const methods=shortcuts?node("div","selection-methods"):bar;
    const modes={point:cad?"选特征":"点选",box:"框选",brush:"画笔",lasso:"套索"};
    const descriptions={point:cad?"点击模型上的特征":"点击一个三角面",box:"拖出矩形，选择当前看得见的面",
      brush:"按住拖动，刷选可见面",lasso:"沿轮廓圈选可见面"};
    for(const [key,name] of Object.entries(modes)){
      const b=button(name,()=>useMode(key));
      b.dataset.mode=key;b.title=descriptions[key];methods.append(b);
    }
    if(!cad){
      s.minusButton=button("减选",()=>{s.minus=!s.minus;s.minusButton.setAttribute("aria-pressed",String(s.minus));});
      s.minusButton.title="开启后从已有选区中移除选中的面";
      methods.append(s.minusButton);
      if(!s.meta.parts&&!s.meta.mount){
        const expand=button(s.meta.colors?"同色扩选":"连通零件",()=>{s.expand=!s.expand;expand.setAttribute("aria-pressed",String(s.expand));useMode("point");});
        expand.title="开启后，点选会扩展到相连的"+(s.meta.colors?"同色面":"整个零件");
        bar.append(expand);
      }
    }
    if(!cad&&!s.meta.colors&&!s.meta.parts&&!s.meta.mount){
      for(const [name,sign] of [["顶面",1],["底面",-1]]){
        bar.append(button(name,()=>{
          const p=s.original.attributes.position;
          let level=-Infinity;
          for(let i=0;i<p.count;i++)level=Math.max(level,sign*p.getY(i));
          const ids=[];
          for(let i=0;i<p.count;i+=3)if([0,1,2].every(j=>sign*p.getY(i+j)===level))ids.push(i/3);
          if(!ids.length)return toast("此方向没有水平端面，请手动选择",true);
          select(s,ids,true);
        }));
      }
    }
    s.lock=button("设为保护区",()=>{
      if(!s.faces.size||state.busy)return;
      remember(s);reset(s);s.protected=new Set([...s.protected,...s.faces]);s.faces=new Set();update(s);
    });
    s.undoButton=button("撤销选区",()=>{if(!state.busy&&s.undo.length){Object.assign(s,s.undo.pop());reset(s);update(s);}});
    s.clearButton=button("清空选区",()=>select(s,[],true));
    s.modify=button("修改这里",async()=>{
      if(document.fullscreenElement)await document.exitFullscreen();
      if(current!==s)return;
      editMode(false);
      $("#messageText").focus();
    });
    s.undoButton.title="还原上一次选区或保护区，不改变已保存的模型";
    s.clearButton.title="清空橙色选区，保留蓝色保护区";
    s.lock.title="保护选中的面，再选择要修改的范围";
    if(cad){
      for(const f of s.meta.features.filter(x=>x.parameter)){
        bar.append(button(f.label,()=>{select(s,range(f),true);focus(s);}));
      }
      s.controller.setView([.22,.86,.65]);
    }
    if(s.meta.hole_faces){
      for(const [key,label] of [["left","左孔壁"],["right","右孔壁"]]){
        const faces=s.meta.hole_faces[key];
        if(faces.length)bar.append(button(label,()=>{
          select(s,faces,true);
          s.controller.setView([0,1,.06]);
        }));
      }
      s.controller.setView([.2,1,.55]);
    }
    if(s.meta.part_ranges){
      for(const f of s.meta.part_ranges)bar.append(button(gearName(f.name),()=>select(s,range(f),true)));
      s.controller.setView([.25,1,.62]);
    }
    if(shortcuts){
      methods.hidden=true;
      const more=button("更多选法",()=>{
        methods.hidden=!methods.hidden;
        more.setAttribute("aria-expanded",String(!methods.hidden));
        if(methods.hidden)useMode("point");
      });
      more.setAttribute("aria-expanded","false");
      bar.append(more,methods);
    }
    bar.append(s.undoButton);
    const edit=state.session.spatial_edit;
    if(edit?.verified){
      s.compareParent=button("对比上版",async()=>{
        const gen=s.generation;
        try{
          const parent=await api("/api/spatial-model?"+params({project:s.project,run:edit.parent}));
          if(current!==s||s.generation!==gen||s.proposal)return;
          if(parent.source!==edit.source)throw new Error("上版产物已经变化");
          editMode(false);
          const area=clear($("#studioProposal"));
          s.candidate=bytes(parent.glb);s.proposal={};s.token=state.dialogue.context_id;
          if(edit.topology_changed||parent.count!==s.meta.count){
            update(s);compare(s,"candidate");
            add(area,node("p","",edit.summary),button("上版",()=>compare(s,"candidate")),button("当前",()=>compare(s,"original")),button("退出对比",()=>{reset(s);update(s);}));
            return;
          }
          update(s);compare(s,"diff");
          add(area,node("strong","","上版 → 当前 · 橙色为变化面"),node("p","",edit.summary),
            button("上版",()=>compare(s,"candidate")),button("当前",()=>compare(s,"original")),
            button("差异",()=>compare(s,"diff")),button("退出对比",()=>{reset(s);update(s);}));
        }catch(e){toast(e.message,true);}
      });
      env.tools.append(s.compareParent);
    }
    const ink=node("canvas","studio-ink");stage.append(ink);
    const pen=ink.getContext("2d",{willReadFrequently:true});
    let points=[],pointer=null;
    const xy=e=>{const r=canvas.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top];};
    canvas.addEventListener("pointerdown",e=>{
      if(e.button!==0||s.mode==="orbit"||s.proposal||pointer!==null)return;
      e.stopImmediatePropagation();
      canvas.setPointerCapture(e.pointerId);
      controls.enabled=false;pointer=e.pointerId;points=[xy(e)];
      ink.width=canvas.clientWidth;ink.height=canvas.clientHeight;
      pen.lineJoin=pen.lineCap="round";pen.strokeStyle="#ffb060";pen.fillStyle="#ffb060";
      pen.lineWidth=s.mode==="brush"?28:2;
    },true);
    function draw(q){
      points.push(q);pen.clearRect(0,0,ink.width,ink.height);
      if(s.mode==="box"){
        const [x,y]=points[0];
        pen.fillRect(x,y,q[0]-x,q[1]-y);return;
      }
      pen.beginPath();pen.moveTo(...points[0]);
      for(const p of points)pen.lineTo(...p);
      if(s.mode==="lasso"){pen.closePath();pen.fill();}
      pen.stroke();
    }
    canvas.addEventListener("pointermove",e=>{
      if(pointer!==e.pointerId)return;
      if(["brush","lasso","box"].includes(s.mode))draw(xy(e));
      else if(Math.hypot(...xy(e).map((v,i)=>v-points[0][i]))>4){
        // A drag in point mode orbits instead of selecting a stray face.
        const [x,y]=xy(e),[px,py]=points.at(-1);
        const spherical=new THREE.Spherical().setFromVector3(camera.position.clone().sub(controls.target));
        spherical.theta-=(x-px)*.01;spherical.phi-=(y-py)*.01;spherical.makeSafe();
        camera.position.setFromSpherical(spherical).add(controls.target);camera.lookAt(controls.target);
        points.push([x,y]);
      }
    },true);
    const end=()=>{pointer=null;controls.enabled=true;pen.clearRect(0,0,ink.width,ink.height);};
    canvas.addEventListener("pointercancel",end,true);
    canvas.addEventListener("pointerup",async e=>{
      if(e.pointerId!==pointer)return;
      e.stopImmediatePropagation();
      const q=xy(e);
      try{
        if(["brush","lasso","box"].includes(s.mode)){
          draw(q);
          const ids=visibleFaces(env,mesh,pen);
          if(cad&&ids.size){
            const features=new Set(Array.from(ids,i=>feature(s,i)));
            if(features.size!==1)return toast("选区跨越多个特征，请点选一处内壁或选择 A、B 端",true);
            select(s,range([...features][0]),true);
          }else if(ids.size)select(s,ids);
          return;
        }
        if(points.length!==1)return;
        const ray=new THREE.Raycaster();
        ray.setFromCamera({x:2*q[0]/ink.width-1,y:1-2*q[1]/ink.height},camera);
        const hit=ray.intersectObject(mesh,false)[0];
        if(!hit)return;
        if(s.mode==="measure"){
          const pos=mesh.worldToLocal(hit.point.clone());
          $("#studioInfo").textContent=s.first?"两点直线距离 "+s.first.distanceTo(pos).toFixed(3)+
            (s.meta.kind==="cad"?" mm":" 模型单位")+" · 三角网格估算":"已记录起点，请点选终点";
          s.first=s.first?null:pos;return;
        }
        const id=hit.faceIndex;
        if(cad){select(s,range(feature(s,id)),true);return;}
        if(s.expand){
          const generation=s.generation;
          end();
          const {faces}=await api("/api/spatial-component?"+params({project:s.project,run:s.run,model:s.meta.id,face:id}));
          if(current===s&&generation===s.generation)select(s,faces);
        }else select(s,[id]);
      }catch(err){toast(err.message,true);}
      finally{if(e.pointerId===pointer)end();}
    },true);
    update(s);
  }
  function visibleFaces(env,mesh,pen){
    const {renderer,camera,THREE}=env;
    const {width:w,height:h}=pen.canvas;
    const mask=pen.getImageData(0,0,w,h).data;
    const ids=new Set(),pixels=new Uint8Array(w*h*4);
    const target=new THREE.WebGLRenderTarget(w,h);
    const material=new THREE.ShaderMaterial({side:THREE.DoubleSide,
      vertexShader:`varying vec3 code;
        void main(){int n=gl_VertexID/3+1;
          code=vec3(float(n&255),float((n>>8)&255),float((n>>16)&255))/255.;
          gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
      fragmentShader:"varying vec3 code; void main(){gl_FragColor=vec4(code,1.);}"});
    const scene=new THREE.Scene(),copy=new THREE.Mesh(mesh.geometry,material);
    scene.background=new THREE.Color(0);copy.matrixAutoUpdate=false;
    copy.matrix.copy(mesh.matrixWorld);scene.add(copy);
    const previous=renderer.getRenderTarget();
    try{
      renderer.setRenderTarget(target);renderer.render(scene,camera);
      renderer.readRenderTargetPixels(target,0,0,w,h,pixels);
    }finally{renderer.setRenderTarget(previous);target.dispose();material.dispose();}
    for(let y=0;y<h;y++)for(let x=0;x<w;x++){
      if(mask[4*(y*w+x)+3]<128)continue;
      const i=((h-1-y)*w+x)*4;
      const id=pixels[i]+256*pixels[i+1]+65536*pixels[i+2]-1;
      if(id>=0&&id<mesh.geometry.attributes.position.count/3)ids.add(id);
    }
    return ids;
  }
  const feature=(s,id)=>s.meta.features.find(f=>id>=f.start&&id<f.start+f.count);
  const range=f=>Array.from({length:f.count},(_,i)=>i+f.start);
  function remember(s){
    s.undo.push({faces:s.faces,protected:s.protected});if(s.undo.length>12)s.undo.shift();
  }
  function select(s,faces,replace=false,restore=null){
    if(state.busy||current!==s)return;
    editMode(false);
    reset(s);
    remember(s);
    if(restore)s.protected=new Set(restore);
    const next=new Set(replace?[]:s.faces);
    for(const i of faces)if(!replace&&s.minus)next.delete(i);else next.add(i);
    s.faces=next;
    update(s);
  }
  function update(s){
    s.generation=(s.generation||0)+1;
    if(s.compareParent)s.compareParent.disabled=!!s.proposal;
    const picking=!!s.selectionLabel&&!s.proposal&&s.mode!=="orbit"&&s.mode!=="measure";
    $("#studioTools").hidden=!picking;
    s.pick.setAttribute("aria-expanded",String(picking));
    s.pick.title=picking?"收起选区工具，恢复拖动浏览":"展开工具，指定要修改的范围";
    s.pick.hidden=s.measure.hidden=!!s.proposal;
    s.measure.setAttribute("aria-pressed",String(s.mode==="measure"));
    for(const b of $("#studioTools").querySelectorAll("[data-mode]"))b.setAttribute("aria-pressed",String(b.dataset.mode===s.mode));
    s.undoButton.hidden=!s.undo.length;
    if(s.minusButton){
      if(!s.faces.size)s.minus=false;
      s.minusButton.hidden=!s.faces.size;
      s.minusButton.setAttribute("aria-pressed",String(!!s.minus));
    }
    const guards=[];
    for(const i of s.protected)guards.push(3*i,3*i+1,3*i+2);
    s.guard.geometry.setAttribute("position",s.original.attributes.position);
    s.guard.geometry.setIndex(guards);s.guard.visible=!!guards.length&&!s.proposal;
    const indices=[];
    for(const i of s.faces)indices.push(3*i,3*i+1,3*i+2);
    s.overlay.geometry.setAttribute("position",s.original.attributes.position);
    s.overlay.geometry.setIndex(indices);
    s.overlay.visible=!!indices.length&&!s.proposal;
    const box=clear($("#studioAttachment")),info=clear($("#studioInfo"));
    const hint=$("#editHint"),selected=s.faces.size>0;
    // The active comparison and its exit/confirmation controls must stay together.
    if(s.proposal)editMode(false);
    $("#editParameters").disabled=!!s.proposal;
    $("#studioChat").classList.toggle("reviewing",!!s.proposal);
    hint.hidden=!!s.proposal;
    hint.textContent=!s.selectionLabel?($("#editParameters").hidden?"记录需求后请通过原建模流程调整。":"修改设计请打开「"+$("#editParameters").textContent+"」，重新核对计划。"):
      selected?(s.meta.parts?"发送后在「齿轮参数」中选择零件颜色。":"橙色为修改区，蓝色为保护区。发送后先预览，确认后才创建版本。"):
      "直接输入可记录需求。要修改局部，请先点击「"+s.selectionLabel+"」。";
    $("#editMessage").textContent=selected?"已选 "+s.faces.size+" 面":s.selectionLabel?"描述与选区":"项目对话";
    $("#messageText").placeholder=!selected?"描述想修改的内容或需要保留的细节":s.meta.mount?"例如，孔距改为80毫米":
      s.meta.kind==="cad"?"例如，直径增加0.3毫米":s.meta.parts?"描述零件配色要求":
      s.meta.colors?"选择色块，或输入目标耗材槽":state.session.agent_design?"描述修改要求，重新规划后核对":"例如，这里平滑一点";
    $("#messageForm button").textContent=selected?(s.meta.parts?"发送并选择颜色":"发送并预览修改"):"记录需求";
    if(s.protected.size)box.append(button("蓝色保护区 · "+s.protected.size+" 面 ×",()=>{
      if(state.busy)return;
      remember(s);reset(s);s.protected=new Set();update(s);
    },"studio-chip studio-guard"));
    if(s.mode==="measure"&&!s.proposal){
      info.textContent="依次点击两个点，测量直线距离。再次点击测距退出。";
    }else if(!s.faces.size&&!picking){
      info.textContent="拖动旋转，滚轮缩放，双击复位";
    }else if(!s.faces.size){
      info.textContent=s.protected.size?"已锁定 "+s.protected.size+" 面，请选择要修改的区域":
        s.meta.kind==="cad"?"选择 A 或 B 端内壁，修改内径":
        s.meta.parts?"点击零件或选择名称，改色作用于整个零件":
        "点选或圈选模型，再次点击「"+s.selectionLabel+"」返回浏览";
    }
    if(!s.faces.size)return;
    const f=s.meta.features&&feature(s,s.faces.values().next().value);
    const faces=s.meta.part_ranges?Array.from(s.faces):null;
    const parts=s.meta.part_ranges?.filter(p=>faces.some(i=>i>=p.start&&i<p.start+p.count)).map(p=>gearName(p.name));
    if(parts)$("#editMessage").textContent=parts.length===1?parts[0]:"已选 "+parts.length+" 个零件";
    else if(f)$("#editMessage").textContent=f.label;
    const label=parts?"已选 "+parts.join("、"):f?f.label+(f.parameter?" · Ø "+s.meta.parameters[f.parameter]+" mm":""):
      "已选 "+s.faces.size+" 面 · 未选 "+(s.meta.count-s.faces.size)+" 面";
    if(s.mode!=="measure"){
      info.append(node("span","",label),button("定位",()=>focus(s)));
      if(!s.proposal)info.append(s.modify,s.lock,s.clearButton);
    }
    box.append(button("◎ "+label+"  ×",()=>select(s,[],true),"studio-chip"));
    if(s.proposal)return;
    const fill=text=>{
      const input=$("#messageText");
      if(input.readOnly||state.busy)return;
      if(input.value.trim()&&input.value!==text&&!window.confirm("替换尚未发送的内容？"))return;
      input.dataset.context=state.dialogue.context_id;
      input.value=text;
      input.focus();
      const value=text.match(/[0-9.]+/);
      if(value)input.setSelectionRange(value.index,value.index+value[0].length);
    };
    const examples=s.meta.kind==="cad"&&f?.parameter?["直径增加0.3毫米","直径减小0.3毫米"]:
      s.meta.kind==="mesh"&&!s.meta.colors&&!s.meta.parts&&!s.meta.mount&&!state.session.agent_design?
        ["这里平滑一点","沿法线外移1%","沿法线内移1%"]:[];
    for(const text of examples){
      const example=button(text,()=>fill(text));
      example.title="填入示例，可修改后发送";box.append(example);
    }
    for(const [index,color] of (s.meta.colors||[]).entries()){
      const b=button(color,()=>fill("这里改为槽 "+(index+1)),"studio-swatch");
      b.style.backgroundColor=color;b.title="槽 "+(index+1)+" · "+color;box.append(b);
    }
  }
  function focus(s){
    if(!s.faces.size)return;
    const {THREE,camera,controls}=s.env;
    const p=s.original.attributes.position,box=new THREE.Box3(),v=new THREE.Vector3();
    for(const id of s.faces)for(let k=0;k<3;k++)box.expandByPoint(v.fromBufferAttribute(p,id*3+k));
    const center=s.mesh.localToWorld(box.getCenter(new THREE.Vector3()));
    const dir=camera.position.clone().sub(controls.target).normalize();
    if(s.meta.kind==="cad")dir.set(.15,feature(s,s.faces.values().next().value).label.startsWith("A")?-1:1,.48).normalize();
    else{
      const i=s.faces.values().next().value*3;
      const a=new THREE.Vector3().fromBufferAttribute(p,i);
      const normal=new THREE.Vector3().fromBufferAttribute(p,i+1).sub(a).cross(v.fromBufferAttribute(p,i+2).sub(a));
      if(normal.lengthSq())dir.copy(normal.normalize());
    }
    camera.position.copy(center).addScaledVector(dir,Math.max(controls.minDistance,box.getSize(v).length()*(s.meta.kind==="cad"?1.95:1.65)));
    controls.target.copy(center);controls.update();
  }
  function attachment(){
    const s=current;
    if(!s?.selectionLabel)return undefined;
    if(s?.protected.size&&!s.faces.size){toast("请先选择修改范围，或解除保护再单独发送文字",true);return false;}
    if(!s?.ready||!s.faces.size)return undefined;
    if(s.proposal){toast("请先取消修改预览或退出对比，再提交新消息",true);return false;}
    if(s.binding!==binding()){toast("版本已变化，请重新选择",true);return false;}
    if([...s.faces].some(i=>s.protected.has(i))){toast("修改区与保护区重叠，请减选或解除保护",true);return false;}
    return {model:s.meta.id,faces:sorted(s.faces),...(s.protected.size?{protected:sorted(s.protected)}:{})};
  }
  function attachLink(card,row){
    if(row.role==="agent"&&row.kind==="proposal"&&!row.target){
      const ref=state.dialogue.messages.find(m=>m.id===row.reply_to);
      if(ref?.selection){
        attachLink(card,ref);
        if(row===state.dialogue.messages.at(-1)&&JSON.stringify(row.binding)===binding())
          card.append(button("预览建议",()=>preview().catch(e=>toast(e.message,true))));
      }
    }
    if(row.role==="agent"&&row.kind!=="proposal"){
      const ref=state.dialogue.messages.find(m=>m.id===row.reply_to);
      if(ref?.selection)attachLink(card,ref);
    }
    if(!row.selection)return;
    const b=button("◎ "+row.selection.label+(row.selection.protected?" · 保护 "+row.selection.protected.count+" 面":"")+" · 回看",async()=>{
      try{
        const s=current,project=state.project;
        const selection=await api("/api/selection?"+params({project,id:row.selection_id}));
        if(s!==current||state.project!==project)return;
        if(s?.ready&&s.selectionLabel&&selection.model===s.meta.id&&row.binding.run_id===s.run){
          select(s,selection.faces,true,selection.protected||[]);focus(s);
          $("#studio").scrollIntoView({block:"nearest"});
        }else await historical(row,selection);
      }catch(e){toast(e.message,true);}
    },"studio-chip");
    card.append(b);
    if(row.id===state.dialogue.pending_id&&JSON.stringify(row.binding)===binding()){
      if(row.selection.parts)card.append(button("按零件改色",()=>$("#gearPaint").scrollIntoView({block:"center"})));
      else card.append(button("预览修改",()=>preview().catch(e=>toast(e.message,true))));
    }
  }
  async function historical(row,selection){
    const model=await api("/api/spatial-model?"+params({project:state.project,run:row.binding.run_id}));
    if(model.id!==selection.model)throw new Error("原模型已变化，无法准确回显");
    await ensureViewerLib();
    const dialog=node("dialog","studio-history"),host=node("div");
    const url=URL.createObjectURL(new Blob([bytes(model.glb)],{type:"model/gltf-binary"}));
    add(dialog,node("strong","","历史版本 · 只读 · "+row.selection.label),button("关闭",()=>dialog.close()),host);
    document.body.append(dialog);dialog.showModal();
    const controller=window.FdmViewer.mount(host,{models:[{url}],picker:{faces:selection.faces,protected:selection.protected,count:model.count,pick:()=>{}}});
    dialog.onclose=()=>{controller.dispose();URL.revokeObjectURL(url);dialog.remove();};
  }
  function reset(s){
    if(s.proposal){
      s.mesh.geometry.copy(s.original);
      s.proposal=null;s.candidate=null;
    }
    clear($("#studioProposal"));
  }
  // surface_glb writes two contiguous, equal-sized Float32 VEC3 arrays.
  function compare(s,mode){
    const geo=s.mesh.geometry;
    geo.copy(s.original);
    s.overlay.visible=false;
    if(mode==="original")return;
    const raw=s.candidate;
    const offset=28+new DataView(raw.buffer).getUint32(12,true);
    const len=(raw.length-offset)/8;
    if(!Number.isInteger(len)||len<=0||len%9)throw new Error("候选预览长度不符");
    const positions=new Float32Array(raw.buffer,offset,len);
    const colors=new Float32Array(raw.buffer,offset+len*4,len);
    if(len!==s.meta.count*9){
      const {THREE}=s.env;
      geo.setAttribute("position",new THREE.BufferAttribute(positions.slice(),3));
      geo.setAttribute("color",new THREE.BufferAttribute(colors.slice(),3));
      geo.deleteAttribute("normal");
      geo.computeVertexNormals();geo.computeBoundingSphere();geo.computeBoundingBox();
      return;
    }
    const p=geo.attributes.position.array,c=geo.attributes.color.array;
    if(mode==="diff"){
      for(let i=0;i<len;i+=9){
        let changed=false;
        for(let j=i;j<i+9;j++)if(p[j]!==positions[j]||c[j]!==colors[j])changed=true;
        for(let j=i;j<i+9;j+=3)c.set(changed?[1,.23,.03]:[.19,.28,.34],j);
      }
    }else c.set(colors);
    p.set(positions);geo.computeVertexNormals();geo.computeBoundingSphere();geo.computeBoundingBox();
  }
  function revise(s,row){
    if(state.busy||current!==s)return;
    reset(s);update(s);
    const input=$("#messageText");
    if(!input.value)input.value=row.text;
    input.dataset.context=state.dialogue.context_id;input.focus();
  }
  document.querySelector("#messageText").addEventListener("input",()=>{
    const s=current;
    if(s?.ready&&!state.busy&&s.proposal){reset(s);update(s);}
  });
  function logAttempt(s,text){
    s.attempts=[...(s.attempts||[]),text].slice(-10);
    showPlan();
  }
  async function planMount(s,row,selection,token,generation,area){
    const plan=await post("/api/design-plan",{params:{mount_selection:row.selection_id}});
    if(s!==current||s.generation!==generation||token!==state.dialogue?.context_id)return;
    if(plan.context_id!==token||plan.revision?.selection!==row.selection_id)throw new Error("选区已更新，请重新规划");
    const rev=plan.revision,old=rev.previous,goal=plan.goal.base;
    const delta="孔距 "+old.pitch_mm+" → "+goal.pitch+" mm · 孔径 "+old.diameter_mm+" → "+goal.diameter+" mm";
    s.faces=new Set(selection.faces);s.protected=new Set(selection.protected||[]);
    s.proposal=plan;s.token=token;
    update(s);clear(area);
    const status=node("p","hint","保留原参考、底板和轮廓要求。双孔对称联动，复核连接、通孔及 "+rev.protected+" 个保护面。只生成待选候选。");
    const execute=button("确认重建候选",async()=>{
      if(state.busy||s!==current||s.proposal!==plan||token!==state.dialogue?.context_id)return;
      if($("#messageText").value.trim())return toast("请先发送新要求",true);
      state.busy=execute.disabled=true;
      status.textContent="重建外形 → 复测轮廓 → 检查底座与保护区…";
      try{
        const result=await post("/api/design-execute",{plan,confirmed:true});
        if(s!==current||s.proposal!==plan||token!==state.dialogue?.context_id)return;
        if(result.status!=="candidate"){
          const step=result.trace.at(-1);
          throw new Error(step.mount_failure||"轮廓复测失败，请检查参考图");
        }
        const next=result.base;
        status.textContent="连接体积 "+old.joint_mm3.toFixed(2)+" → "+next.joint_mm3.toFixed(2)+
          " mm³ · 双孔贯通 · 孔至外形投影 "+next.appearance_clearance_mm+" mm · X 向边距 "+next.edge_clearance_mm+" mm";
        logAttempt(s,"visual.mount · "+delta+" · "+status.textContent);
        execute.hidden=true;
        area.append(button("对比两个候选",()=>library?.compareMount(rev.parent,result.id)));
      }catch(e){
        if(s===current&&s.proposal===plan){
          status.textContent="已停止 · "+e.message;
          logAttempt(s,"visual.mount · "+delta+" · "+status.textContent);
          execute.disabled=false;
        }
      }finally{state.busy=false;}
    },"button primary");
    add(area,node("strong","","安装接口修订"),node("p","",delta),status,execute,
      button("调整要求",()=>revise(s,row)),button("取消",()=>{if(!state.busy){reset(s);update(s);}}));
  }
  async function preview(){
    const s=current,token=state.dialogue.context_id;
    if(!s?.ready)return;
    reset(s);update(s);
    const generation=s.generation;
    editMode(false);
    const area=clear($("#studioProposal"));
    const latest=state.dialogue.messages.at(-1);
    const row=latest?.role==="agent"?state.dialogue.messages.find(m=>m.id===latest.reply_to):latest;
    if(!row?.selection||row.selection.model!==s.meta.id)return;
    area.append(node("p","hint","核对当前版本 → 生成候选 → 检查保护区与尺寸…"));
    try{
      const selection=await api("/api/selection?"+params({project:s.project,id:row.selection_id}));
      if(s!==current||generation!==s.generation)return;
      if(s.meta.mount)return await planMount(s,row,selection,token,generation,area);
      const proposal=await post("/api/spatial-preview",{context_id:token});
      if(current!==s||s.generation!==generation||state.dialogue?.context_id!==token)return;
      logAttempt(s,(proposal.tool||proposal.kind)+" · 预览通过 · "+proposal.summary);
      s.faces=new Set(selection.faces);s.protected=new Set(selection.protected||[]);s.proposal=proposal;s.token=token;
      s.candidate=bytes(proposal.glb);delete proposal.glb;
      update(s);compare(s,"candidate");
      const actions=node("div","studio-views");
      const by=node("input"),note=node("input"),check=node("input");
      by.placeholder="审核人";note.placeholder="审核意见";check.type="checkbox";
      const choices=[["original","原版"],["candidate","候选"]];
      if(!proposal.topology_changed)choices.push(["diff","差异"]);
      for(const [key,label] of choices){
        const b=button(label,()=>{compare(s,key);for(const el of actions.children)el.classList.toggle("chosen",el===b);});
        b.classList.toggle("chosen",key==="candidate");actions.append(b);
      }
      clear(area);
      add(area,node("strong","",latest.role==="agent"?"Agent 建议预览":"修改预览"),node("p","",proposal.summary),
        node("p","",comparison(proposal.comparison)),node("p","hint","局部复测完成。装配间隙、打印风险与切片需在新版本另验。"),actions);
      const paint=proposal.kind==="paint";
      if(paint)add(area,by,note,add(node("label"),check," 我确认此源工程及改色方案，批准新版本的源与配色两步"));
      const id=newRequestId();
      const confirm=button(paint?"新建版本并上色":proposal.kind==="cad"?"新建版本并复测":"新建版本待审核",async()=>{
        if(state.busy||current!==s||s.proposal!==proposal||state.dialogue.context_id!==token)return;
        if($("#messageText").value.trim())return toast("请先发送新要求并重新预览",true);
        if(paint&&(!check.checked||!by.value.trim()||!note.value.trim()))return toast("请完整填写审核信息",true);
        confirm.disabled=state.busy=true;
        const label=confirm.textContent;
        confirm.textContent="正在生成并复核…";
        try{
          const receipt=await post("/api/spatial-apply",{request_id:id,context_id:token,proposal:proposal.id,
            confirmed:true,...(paint?{approve_paint:true,by:by.value.trim(),note:note.value.trim()}:{})});
          await refreshSession();
          toast("已保存版本 "+receipt.run_id.slice(-8)+" · "+proposal.summary);
        }catch(err){toast(err.message,true);await refreshSession().catch(()=>{});}
        finally{state.busy=confirm.disabled=false;confirm.textContent=label;}
      },"button primary");
      add(area,confirm,button("调整要求",()=>revise(s,row)),button("取消",()=>{reset(s);update(s);}));
    }catch(e){
      if(current===s&&s.generation===generation&&state.dialogue?.context_id===token){
        logAttempt(s,"预览已停止 · "+e.message);
        reset(s);update(s);area.append(node("p","hint","预览已停止 · "+e.message),button("调整要求",()=>revise(s,row)));
      }
    }
  }
  return {refresh,close,attachment,attachLink,preview,editMode};
})();
