// Run with node --test tests/workflow.test.cjs. No npm dependencies.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const read=file=>fs.readFileSync(path.join(__dirname,'../src/fdm/web/static',file),'utf8');
const context=vm.createContext({document:{querySelector:()=>({}),addEventListener(){}}});
vm.runInContext(read('workflow.js')+'\n'+read('trial.js')+'\n'+read('app.js'),context);
const {workflowGroups,meta}=context;
function groups(ids,current,started=true,route='reconstruction'){
  const stages=ids.split(' ').map(id=>({id,status:id===current?'pending':'done'}));
  return workflowGroups({stages,current_stage:current},route,started);
}
const model='generate analyze plan manufacture verify parts package slice slice-audit review';
test('show preparation before freezing inputs and preserve all engine steps',()=>{
  const first=groups(model,'generate',false);
  assert.equal(first.length,5);
  assert.ok(first[0].active);
  const rows=groups(model,'verify');
  assert.equal(rows.flatMap(g=>g.rows.map(r=>r.id)).join(' '),model);
  assert.equal(rows[2].target.id,'verify');
  assert.equal(rows[2].name,'优化模型');
  assert.ok(rows[2].active);
  assert.ok(groups(model,null).every(g=>g.done));
});
test('legacy project retains all steps and localizes them',()=>{
  const rows=groups('01_views 02_geometry 03_mesh 04_palette 05_parts 06_package 07_slice 08_review','04_palette');
  assert.equal(rows.length,5);
  for(const row of rows.flatMap(g=>g.rows))assert.match(meta(row.id).name,/[一-龥]/);
});
test('paint pipeline and blocked plans retain the current operation',()=>{
  const paint=groups('source color-plan recolor slice slice-audit review','color-plan',true,'recolor');
  assert.equal(paint.length,4);
  assert.equal(paint[1].name,'配置颜色');
  const blocked=workflowGroups({current_stage:'plan',stages:[{id:'plan',status:'done'}]},'reconstruction',true);
  assert.equal(blocked[0].done,false);
});

test('paint handoff shows the recorded model before an unstarted slice; a failed slice stays visible',()=>{
  const paint={id:'recolor',status:'done',artifacts:[{path:'recolor/model.3mf',valid:null},{path:'recolor/color-report.json',valid:null}]};
  const slice={id:'slice',status:'pending'},rows=[paint,slice],next={stage:'slice',action:'execute_pending_stage'};
  const screen=(selected=null,open=false,job=false)=>context.paintCardStage(rows,'slice',selected,open,next,job);
  assert.equal(screen(),'recolor');
  assert.equal(screen(null,true),'slice');
  assert.equal(screen('source'),'source');
  assert.equal(screen(null,false,true),'slice');
  slice.status='failed';assert.equal(screen(),'slice');slice.status='pending';
  next.action='inspect_invalid_evidence';assert.equal(screen(),'slice');next.action='execute_pending_stage';
  paint.artifacts[0].valid=false;assert.equal(screen(),'slice');
});

test('slice confirmation is separate, cancellable and bound to the displayed version',async()=>{
  const sent=[];
  const browser=vm.createContext({document:{querySelector:()=>({}),addEventListener(){}},
    window:{confirm:()=>false},sent});
  vm.runInContext(read('workflow.js')+'\n'+read('app.js')+`
    state.project='misc/sample';state.session={active_run:'v1',next:{stage:'slice'}};
    state.dialogue={context_id:'ctx1'};toast=()=>{};watchJob=()=>{};
    api=async(path,o)=>{sent.push([path,JSON.parse(o.body)]);return {id:'job'};};
  `,browser);
  const binding={project:'misc/sample',run:'v1',expected_stage:'slice',context_id:'ctx1'};
  await browser.startExecution(binding);
  assert.equal(sent.length,0);
  browser.window.confirm=()=>true;
  await browser.startExecution({...binding,expected_stage:'recolor'});
  await browser.startExecution({...binding,context_id:'older'});
  assert.equal(sent.length,0);
  await browser.startExecution(binding);
  assert.deepEqual(JSON.parse(JSON.stringify(sent)),[['/api/execute',{...binding,confirmed:true}]]);
});

test('late source check from another run cannot update the active import card',async()=>{
  const replies=[],shown=[];
  const browser=vm.createContext({document:{querySelector:()=>({}),addEventListener(){}},
    replies,shown,URLSearchParams,studio:{refresh(){}}});
  vm.runInContext(read('app.js')+`
    api=()=>new Promise(resolve=>replies.push(resolve));
    renderDetails=()=>shown.push(state.session.active_run);
    state.project='misc/test';state.focus='source';state.session={active_run:'old'};
    recolorSourceCheck({sha256:'a'});recolorSourceCheck({sha256:'a'});
    state.session.active_run='new';state.drafts={};
    recolorSourceCheck({sha256:'b'});
  `,browser);
  assert.equal(replies.length,2);
  replies[1]({source_sha256:'b',compatible:false,reason:'两个实例'});
  await new Promise(resolve=>setImmediate(resolve));
  replies[0]({source_sha256:'a',compatible:true});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(shown,['new']);
  assert.equal(vm.runInContext('state.drafts.sourceCheck.status',browser),'incompatible');
});

test('cancelling source replacement does not create or select a run',async()=>{
  const sent=[];
  const browser=vm.createContext({document:{querySelector:()=>({}),addEventListener(){}},
    window:{confirm:()=>false},sessionStorage:{getItem:()=>null},sent});
  vm.runInContext(read('app.js')+`
    state.project='misc/test';state.session={active_run:'original'};
    api=(...args)=>sent.push(args);
  `,browser);
  await browser.createRun({start:false,prompt:'重新导入？'});
  assert.deepEqual(sent,[]);
  assert.equal(vm.runInContext('state.session.active_run',browser),'original');
});

test('recolor branch submits frozen baseline and retries a lost response with the same ID',async()=>{
  const store=new Map(), calls=[];
  const browser=vm.createContext({
    document:{querySelector:()=>({textContent:'fixture'}),addEventListener(){}},
    window:{confirm:()=>true},
    sessionStorage:{getItem:k=>store.get(k),setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k)},
    calls
  });
  vm.runInContext(read('workflow.js')+'\n'+read('app.js')+`
    state.project='misc/test';
    state.session={active_run:'base'};
    toast=()=>{};
    newRequestId=()=>'a'.repeat(32);
    resetSelection=()=>{};
    refreshSession=async()=>{};
    api=async(url,opts)=>{
      calls.push([url,JSON.parse(opts.body)]);
      if(url==='/api/recolor-impact')return {base_sha256:'digest'};
      if(calls.length===2)throw new Error('lost response');
      return {run_id:'child'};
    };`,browser);
  await browser.forkRecolor();
  assert.equal(store.size,1);
  await browser.forkRecolor();
  assert.equal(store.size,0);
  assert.equal(calls.length,3);
  assert.equal(calls[1][0],'/api/fork-recolor');
  assert.equal(calls[1][1].base_sha256,'digest');
  assert.deepEqual(calls[1],calls[2]);
});
test('local color drafts only read explicit requests bound to the current run',()=>{
  const message={role:'user',binding:{run_id:'child'},text:'把正面改为槽 2'};
  const result=context.regionRequest(message,'child');
  assert.equal(result.name,'正面');
  assert.equal(result.slot,2);
  assert.equal(context.regionRequest(message,'parent'),null);
  assert.equal(context.regionRequest({...message,role:'agent'},'child'),null);
  for(const text of ['把正面改为槽 2 并执行','把正面改为槽 0','请给眼睛上色']){
    assert.equal(context.regionRequest({...message,text},'child'),null);
  }
});
test('CAD has its own measurement and design review stages',()=>{
  const rows=groups('cad measure review','measure',true,'parametric');
  assert.deepEqual(Array.from(rows,g=>g.name),['生成实体','复测尺寸','设计确认']);
  assert.ok(rows[1].active);
});
test('candidate scores require matching projections and frozen reference bytes',()=>{
  const a={views:['front'],quality:{projection:'registered'},files:{'inputs/original/front.png':'a'}};
  assert.equal(context.sameProjection(a,a),true);
  assert.equal(context.sameProjection(a,{...a,views:['left']}),false);
  assert.equal(context.sameProjection(a,{...a,files:{'inputs/original/front.png':'b'}}),false);
  assert.equal(context.sameProjection(a,{...a,quality:{projection:'centered-max-axis'}}),false);
});

test('assembly uses independent design review',()=>{
  const steps=groups('split orient review','review');
  assert.equal(steps.map(s=>s.name).join('/'),'拆件与装配/打印方向/设计复核');
});

test('assembly follows verification and replacement without resetting valid drafts',()=>{
  const elements={};
  const document={addEventListener(){}, querySelector(key){
    return elements[key]??={dataset:{},options:[{},{}],classList:{toggle(){},add(){}}};
  }};
  const app=vm.createContext({document});
  vm.runInContext(read('workflow.js')+'\n'+read('app.js'),app);
  const state=vm.runInContext('state',app);
  const source={id:'generate',status:'approved',artifacts:[{path:'generate/source.glb',sha256:'one'}]};
  const verify={id:'verify',status:'pending'};
  state.project='test';state.route='reconstruction';
  state.session={active_run:'one',progress:{stages:[source,verify]}};
  app.setupAssembly();
  const picker=elements['#assemblyStage'],draft=elements['#assemblyPlan'];
  assert.equal(picker.options[1].disabled,true);
  draft.value='keep';
  verify.status='done';app.setupAssembly();
  assert.equal(picker.options[1].disabled,false);
  assert.equal(draft.value,'keep');
  picker.value='manufacture';picker.onchange();draft.value='expired';
  verify.status='pending';app.setupAssembly();
  assert.equal(picker.options[1].disabled,true);
  assert.equal(picker.value,'generate');
  assert.equal(draft.value,'');
  draft.value='old';
  source.artifacts[0].sha256='two';app.setupAssembly();
  assert.equal(draft.value,'');
});
test('recovery uses the Run decision and never retries a known or uncertain prompt',()=>{
  const app=vm.createContext({document:{querySelector:()=>({}),addEventListener(){}}});
  vm.runInContext(read('workflow.js')+'\n'+read('app.js'),app);
  const forms=[],messages=[];
  app.node=(_,kind,text)=>text;
  app.renderRetryForm=(_,row,interrupted)=>forms.push([row.id,interrupted]);
  const container={append:text=>messages.push(text)};
  const row={id:'generate',status:'running'};
  const next={stage:row.id,action:'inspect_or_resume_existing',retry_allowed:false};
  app.renderRecovery(container,row,next);
  assert.match(messages.pop(),/fdm resume/);
  app.renderRecovery(container,row,{...next,action:'inspect_ambiguous_submission'});
  assert.match(messages.pop(),/避免重复提交/);
  app.renderRecovery(container,row,{...next,stage:'plan',retry_allowed:true});
  assert.deepEqual(forms,[]);
  app.renderRecovery(container,row,{...next,retry_allowed:true});
  assert.deepEqual(forms,[['generate',true]]);
});
test('material review displays estimates only with verified embedded paint',async()=>{
  const app=vm.createContext({document:{querySelector:()=>({}),addEventListener(){}},URLSearchParams});
  vm.runInContext(read('workflow.js')+'\n'+read('app.js'),app);
  vm.runInContext('state.session={active_run:"fixture"}',app);
  const messages=[];
  const box={isConnected:true,append(...items){messages.push(...items)}};
  app.node=(tag,kind,text)=>text||box;
  const materials={schema:'fdm.recolor.materials.v1',studio_version:'02.09.02.62',
    profile:{printer_settings_id:'A1',print_settings_id:'Standard'},
    filament_slots:[{slot:2,color_hex:'#0000FF',preset:'PLA'}],estimated_g_by_object_slot:{2:4.08}};
  app.api=async()=>({materials});
  await app.renderMaterialReview({append(){}},'slice-audit/slice-validation.json');
  assert.match(messages.pop(),/没有逐面颜色/);
  materials.embedded_mesh_and_paint_match=true;
  await app.renderMaterialReview({append(){}},'slice-audit/slice-validation.json');
  assert.match(messages.join(' '),/槽 2 .*预计 4\.08 g/);
  assert.match(messages.pop(),/AMS/);
});
test('trial report preserves signed gaps and server totals for mixed orientations',()=>{
  const item={name:'底座',total_g:{delta:1},time_s:{delta:-30},material_cost:{delta:0.1}};
  const report={parts:[item],currency:'CNY',totals:{total_g:{delta:-2},time_s:{delta:10},material_cost:{delta:-0.2}}};
  const rows=context.trialRows(report);
  assert.equal(rows.length,6);
  assert.equal(rows[1][2].delta,-30);
  assert.equal(rows[3][0],'合计');
  assert.equal(rows[3][2].delta,-2);
  assert.match(rows[5][1],/CNY/);
  report.clearance={radial_gap_mm:{measured:-0.1},end_gap_mm:{measured:0}};
  const gaps=context.trialRows(report).slice(-2);
  assert.equal(gaps[0][2].measured,-0.1);
  assert.equal(gaps[1][2].measured,0);
});

test("gear comparisons report measured gaps and refuse incomplete evidence",()=>{
  const record=gap=>({plan:{schema:"fdm.planetary.v1",goal:{gap:0.3,carrier:true}},
    trace:[{failed:[],samples:360,collisions:0,under_gap:0,bearings:{
      ring:{gap_mm:gap},sun:{gap_mm:0.42},planet0:{gap_mm:0.41},planet1:{gap_mm:0.43},planet2:{gap_mm:0.44}}}]});
  assert.match(context.gearComparison(record(.34),record(.38)),/0.340 → 0.380 mm/);
  const missing=record(.34);
  delete missing.trace[0].bearings.sun;
  assert.throws(()=>context.gearComparison(missing,record(.38)),/间隙/);
  assert.throws(()=>context.gearComparison(record(.34),record(null)),/间隙/);
  assert.throws(()=>context.gearComparison({},record(.34)),/证据/);
});

test('one suggested action follows review, selection, proposal and parameter editing',()=>{
  const choose=(flags,...ids)=>context.preferredAction(flags,new Set(ids));
  assert.equal(choose({},'stage','review','message'),'review');
  assert.equal(choose({editing:true},'stage','review','message'),'message');
  assert.equal(choose({editing:true},'proposal','review','message'),'proposal');
  assert.equal(choose({},'cadCreate','cadPreview','stage'),'cadCreate');
  assert.equal(choose({},'boxConfirm','boxPlan','review'),'boxConfirm');
  assert.equal(choose({},'boxExternal','message'),'boxExternal');
  assert.equal(choose({},'intake','newRun','stage'),'intake');
  assert.equal(choose({stage:true},'review','stage'),'stage');
  assert.equal(choose({},'stage','newRun'),'newRun');
  assert.equal(choose({},'intake','panel'),'panel');
  assert.equal(choose({editing:true},'panel','message'),'message');
  assert.equal(choose({},'panel','proposal','review'),'proposal');
  assert.equal(choose({}),undefined);
});

test('model toolbar offers only applicable selection tools',()=>{
  const tools=context.selectionTool;
  const mesh={kind:'mesh'};
  assert.equal(tools(mesh,'manual',true),null);
  assert.equal(tools(mesh,'comfyui',false),null);
  assert.equal(tools(mesh,'manual',false),'选择区域');
  assert.equal(tools({kind:'cad'}),'选择内壁');
  assert.equal(tools({...mesh,parts:['sun']},'manual',true),'零件改色');
  assert.equal(tools({...mesh,mount:{}},'manual',false),'选择孔壁');
  assert.equal(tools({kind:'paint'}),'选择改色区域');
  assert.equal(tools({...mesh,colors:['#112233']}),'选择改色区域');
});
