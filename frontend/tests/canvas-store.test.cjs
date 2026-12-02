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
 return {s:mod.exports.useStudioStore,values,api,deny:()=>fail=true};
}
for(const raw of ['null','[]','{"script":{"x":"wrong","y":1}}','{"script":{"x":1,"y":null}}']){
 test('invalid stored layout does not enter state: '+raw,async()=>{const {s,values}=setup();values.set('frameforge:positions:A',raw);await s.getState().openProject('A');assert.equal(JSON.stringify(s.getState().positions),'{}');});
}
test('storage denied keeps interactive layout and reports it',async()=>{const {s,deny}=setup();await s.getState().openProject('A');deny();assert.doesNotThrow(()=>s.getState().savePositions({script:{x:12,y:34}}));assert.equal(s.getState().positions.script.x,12);assert.match(s.getState().error,/布局|存储/);});
test('late foreign or stale run cannot contaminate selected project',async()=>{const {s}=setup();await s.getState().openProject('B');s.getState().setRun({id:'old',project_id:'A',input_revision:2});assert.equal(s.getState().run,null);s.getState().setRun({id:'old2',project_id:'B',input_revision:1});assert.equal(s.getState().run,null);s.getState().setRun({id:'ok',project_id:'B',input_revision:2});assert.equal(s.getState().run.id,'ok');});
test('unsaved visual draft blocks destructive navigation until saved or discarded',async()=>{const {s}=setup();await s.getState().openProject('A','design');s.getState().setNavigationGuard('请先保存版本');s.getState().setTab('video');s.getState().setView('home');await s.getState().openProject('B');assert.equal(s.getState().tab,'design');assert.equal(s.getState().view,'studio');assert.equal(s.getState().project.id,'A');assert.equal(s.getState().error,'请先保存版本');s.getState().setNavigationGuard('');s.getState().setTab('canvas');assert.equal(s.getState().tab,'canvas');});

// Regression: refreshing the project list used to unmount QuickCreation before its quote arrived.
test('background project refresh preserves the mounted workspace boot gate',async()=>{const {s}=setup();await s.getState().initialize();assert.equal(s.getState().loading,false);const refresh=s.getState().loadProjects();assert.equal(s.getState().loading,false);await refresh;assert.equal(s.getState().loading,false);});
test('busy navigation guard also prevents opening a competing project dialog',()=>{const {s}=setup();s.getState().setNavigationGuard('正在处理');s.getState().setModal({kind:'project',mode:'new'});assert.equal(s.getState().modal,null);s.getState().setNavigationGuard('');s.getState().setModal({kind:'project',mode:'new'});assert.equal(s.getState().modal.kind,'project');});

test('startup restores export session before rendering any interim home view',async()=>{const {s,values,api}=setup();values.set('frameforge:session',JSON.stringify({view:'studio',tab:'export',projectId:'A'}));api.listProjects=async()=>[{id:'A'}];const displayed=[];s.subscribe(state=>{if(!state.loading)displayed.push([state.view,state.tab,state.project?.id]);});await s.getState().initialize();assert.ok(displayed.length);for(const row of displayed)assert.deepEqual(row,['studio','export','A']);});

test('navigation requested before a busy guard cannot commit after the guard is cleared',async()=>{const {s,api}=setup();await s.getState().openProject('A');let resolve;api.getProject=()=>new Promise(r=>{resolve=r;});const late=s.getState().openProject('B');s.getState().setNavigationGuard('正在准备创作');s.getState().setNavigationGuard('');resolve({id:'B',revision:1,status:'draft'});await late;assert.equal(s.getState().project.id,'A');});
