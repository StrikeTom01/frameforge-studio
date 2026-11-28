// Read source into an isolated VM; no app database/network/browser writes.
const fs=require('fs'),vm=require('vm'),path=require('path');
const req=require('module').createRequire(path.join(process.cwd(),'package.json'));
const ts=req('typescript');
const code=ts.transpileModule(fs.readFileSync('src/state/store.ts','utf8'),{
  compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}
}).outputText;
const values=new Map();let denyPositions=false;
const api={getProject:async id=>({id,revision:1,status:'draft',script:''}),listRuns:async()=>({runs:[]}),listProjects:async()=>[]};
const mod={exports:{}};
vm.runInNewContext(code,{module:mod,exports:mod.exports,require:id=>id==='../api/client'?{api}:req(id),
  localStorage:{getItem:k=>values.get(k)??null,setItem:(k,v)=>{
    if(denyPositions&&k.startsWith('frameforge:positions:'))throw Error('QuotaExceededError');values.set(k,v);
  }},console});
(async()=>{
  const s=mod.exports.useStudioStore;
  await s.getState().openProject('A','canvas');
  denyPositions=true;let thrown='';
  try{s.getState().savePositions({script:{x:100,y:200}});}catch(e){thrown=e.message;}
  console.log(JSON.stringify({probe:'position-storage-failure',thrown,positions:s.getState().positions}));
  denyPositions=false;values.set('frameforge:positions:B','null');
  await s.getState().openProject('B','canvas');
  console.log(JSON.stringify({probe:'valid-json-invalid-position-schema',project:s.getState().project.id,positions:s.getState().positions}));
  s.getState().setRun({id:'old-A-run',project_id:'A',input_revision:1,status:'waiting_approval'});
  console.log(JSON.stringify({probe:'late-run-response',project:s.getState().project.id,runProject:s.getState().run.project_id}));
})().catch(e=>{console.error(e);process.exitCode=1;});
