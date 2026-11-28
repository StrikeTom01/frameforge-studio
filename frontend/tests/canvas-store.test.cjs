const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'), vm=require('node:vm'), path=require('node:path');
const ts=require('typescript');
function setup(){
 const values=new Map();let fail=false;
 const code=ts.transpileModule(fs.readFileSync(path.join(__dirname,'../src/state/store.ts'),'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
 const mod={exports:{}};
 const api={getProject:async id=>({id,revision:2,status:'draft',script:''}),listRuns:async()=>({runs:[]}),listProjects:async()=>[]};
 vm.runInNewContext(code,{module:mod,exports:mod.exports,require:id=>id==='../api/client'?{api}:require(id),localStorage:{getItem:k=>values.get(k)??null,setItem:(k,v)=>{if(fail)throw Error('QuotaExceededError'); values.set(k,v);}}});
 return {s:mod.exports.useStudioStore,values,deny:()=>fail=true};
}
for(const raw of ['null','[]','{"script":{"x":"wrong","y":1}}','{"script":{"x":1,"y":null}}']){
 test('invalid stored layout does not enter state: '+raw,async()=>{const {s,values}=setup();values.set('frameforge:positions:A',raw);await s.getState().openProject('A');assert.equal(JSON.stringify(s.getState().positions),'{}');});
}
test('storage denied keeps interactive layout and reports it',async()=>{const {s,deny}=setup();await s.getState().openProject('A');deny();assert.doesNotThrow(()=>s.getState().savePositions({script:{x:12,y:34}}));assert.equal(s.getState().positions.script.x,12);assert.match(s.getState().error,/布局|存储/);});
test('late foreign or stale run cannot contaminate selected project',async()=>{const {s}=setup();await s.getState().openProject('B');s.getState().setRun({id:'old',project_id:'A',input_revision:2});assert.equal(s.getState().run,null);s.getState().setRun({id:'old2',project_id:'B',input_revision:1});assert.equal(s.getState().run,null);s.getState().setRun({id:'ok',project_id:'B',input_revision:2});assert.equal(s.getState().run.id,'ok');});
test('unsaved visual draft blocks destructive navigation until saved or discarded',async()=>{const {s}=setup();await s.getState().openProject('A','design');s.getState().setNavigationGuard('请先保存版本');s.getState().setTab('video');s.getState().setView('home');await s.getState().openProject('B');assert.equal(s.getState().tab,'design');assert.equal(s.getState().view,'studio');assert.equal(s.getState().project.id,'A');assert.equal(s.getState().error,'请先保存版本');s.getState().setNavigationGuard('');s.getState().setTab('canvas');assert.equal(s.getState().tab,'canvas');});
