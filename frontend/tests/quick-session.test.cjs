const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const ts = require('typescript');
function library(storage = {}) {
  const context = { exports:{}, localStorage: {
    getItem:k=>storage[k]??null, setItem:(k,v)=>{storage[k]=v;},removeItem:k=>{delete storage[k];},
  }};
  vm.runInNewContext(ts.transpileModule(fs.readFileSync(path.join(__dirname,'../src/features/quick/session.ts'),'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText,context);
  return { api:context.exports,context,storage };
}
test('reference selection actually changes auto mode and rejects silently unused materials',()=>{
  const {api}=library();const img={type:'image/png',size:1};
  assert.equal(api.referenceMode('auto',[]),'text-to-video');
  assert.equal(api.referenceMode('auto',[img]),'reference');
  assert.ok(api.referenceError('text-to-video',[img]));
  assert.equal(api.referenceError('reference',[img]),null);
});
test('first/last requires exactly two images and cannot quietly discard audio',()=>{
  const {api}=library();const img={type:'image/png',size:1};
  assert.ok(api.referenceError('first-last',[img]));
  assert.equal(api.referenceError('first-last',[img,img]),null);
  assert.ok(api.referenceError('first-last',[img,{type:'audio/mpeg',size:1}]));
  assert.ok(api.referenceError('first-frame',[img,img]));
});
test('reference counts MIME and size limits checked before creating a project',()=>{
  const {api}=library();
  assert.ok(api.referenceError('auto',Array.from({length:10},()=>({type:'image/png',size:1}))));
  assert.ok(api.referenceError('auto',[{type:'image/png',size:16*1024*1024}]));
  assert.ok(api.referenceError('auto',[{type:'text/plain',size:1}]));
});
test('corrupt/incomplete persisted session does not crash the homepage',()=>{
  const {api,storage}=library();
  storage[api.QUICK_SESSION_KEY]='{'; assert.equal(api.readQuickSession(),null);
  storage[api.QUICK_SESSION_KEY]=JSON.stringify({version:1,requestId:'x',concept:'x',phase:'submitting',references:[]});
  assert.equal(api.readQuickSession(),null);
});
test('unknown submission keeps the exact quote and recovery identity after reload',()=>{
  const {api}=library();
  const s={version:1,requestId:'stable-request',concept:'test concept',duration:4,resolution:'768p',ratio:'16:9',mode:'text-to-video',phase:'submitting',references:[],expectedFiles:0,projectId:'p',quote:{quote_id:'original',estimated_rmb:1,maximum_rmb:2},expiresAt:1};
  api.saveQuickSession(s);
  const found=api.readQuickSession();assert.equal(found.phase,'submitting');assert.equal(found.quote.quote_id,'original');assert.equal(found.requestId,'stable-request');
});
test('storage failure must abort paid-intent persistence instead of pretending it succeeded',()=>{
  const {api,context}=library();context.localStorage.setItem=()=>{throw Error('quota');};
  assert.throws(()=>api.saveQuickSession({version:1}),/quota/);
});

test('unknown or unreadable original order cannot discard its recovery record',()=>{const {api}=library();const s={phase:'task',taskId:'original'};for(const task of [null,{id:'original',status:'reconciliation_required'},{id:'original',status:'retryable_failed'},{id:'original',status:'running'},{id:'other',status:'completed'}])assert.equal(api.canStartNewSession(s,task),false);for(const status of ['completed','dry_run','cancelled'])assert.equal(api.canStartNewSession(s,{id:'original',status}),true);assert.equal(api.canStartNewSession({phase:'submitting'},null),false);});

test('delivery failure keeps the original order even when retry is exhausted or credentials change',()=>{const {api}=library();const s={phase:'task',taskId:'t',projectId:'p'};for(const can_retry of [true,false]){const task={id:'t',project_id:'p',status:'failed',can_retry,provider_job_id:'accepted',submission_phase:'accepted',errors:[{code:'DOWNLOAD_FAILED'}]};assert.equal(api.canStartNewSession(s,task),false);}assert.equal(api.canStartNewSession(s,{id:'t',project_id:'p',status:'failed',can_retry:false,submission_phase:'not_started'}),true);assert.equal(api.canStartNewSession(s,{id:'t',project_id:'p',status:'failed',can_retry:false,errors:[{code:'REMOTE_GENERATION_FAILED'}]}),true);assert.equal(api.canStartNewSession(s,{id:'t',project_id:'other',status:'completed'}),false);});
