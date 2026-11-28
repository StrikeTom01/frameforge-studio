import test from 'node:test';
import assert from 'node:assert/strict';
import { normalizeVideoDraft, loadVideoDraft, saveVideoDraft, taskVideoDraft, hasUnrestorableReferences, sortVideoVersions } from '../src/state/videoDraft.ts';
const task = parameters => ({id:'old',status:'completed',provider:'minimax-h3',attempt:1,result:{},errors:[],parameters});
const base = {prompt:'湖泊',duration:4,resolution:'768p',mode:'reference',images:[],videos:[],audios:[],selectedShot:'',ratio:'16:9'};
test('canonical images/videos/audios asset tokens recover all local reference IDs', () => {
  const restored=taskVideoDraft(task({images:['asset://im1/hash1','asset://im2/hash2'],videos:['asset://v1/hash3'],audios:['asset://a1/hash4'],prompt:'历史',duration_sec:8,mode:'reference',resolution:'2k',aspect_ratio:'9:16'}),'','16:9');
  assert.deepEqual(restored.images,['im1','im2']);assert.deepEqual(restored.videos,['v1']);assert.deepEqual(restored.audios,['a1']);assert.equal(restored.duration,8);assert.equal(restored.resolution,'2k');assert.equal(restored.ratio,'9:16');
});
test('legacy refs stay compatible and explicit empty asset list wins',()=>{
  assert.deepEqual(taskVideoDraft(task({image_refs:['asset://legacy/hash']}),'','16:9').images,['legacy']);
  assert.deepEqual(taskVideoDraft(task({image_asset_ids:[],images:['asset://old/hash']}),'','16:9').images,[]);
  assert.deepEqual(taskVideoDraft(task({video_asset_ids:['new'],videos:['asset://old/hash']}),'','16:9').videos,['new']);
});
test('remote URLs and malformed tokens are ignored with unsupported-reference signal',()=>{
  const old=task({images:['https://example.invalid/ref.png','asset://valid/hash','asset://missinghash'],videos:['data:video/mp4;base64,AA']});
  assert.deepEqual(taskVideoDraft(old,'','16:9').images,['valid']);assert.equal(hasUnrestorableReferences(old),true);
  assert.equal(hasUnrestorableReferences(task({videos:['asset://good/hash']})),false);
});
test('duration boundaries are enforced and invalid persisted parameters fall back safely',()=>{
  for(const duration of [4,8,15])assert.equal(normalizeVideoDraft({...base,duration}).duration,duration);
  for(const duration of [0,3,16,4.5,NaN,Infinity,undefined])assert.equal(normalizeVideoDraft({...base,duration}).duration,4);
  assert.equal(taskVideoDraft(task({duration_sec:'8'}),'','16:9').duration,8);
  const d=normalizeVideoDraft({mode:'unknown',resolution:'8k',images:'oops'},'默认创意','1:1');assert.equal(d.mode,'text-to-video');assert.equal(d.resolution,'768p');assert.deepEqual(d.images,[]);assert.equal(d.ratio,'1:1');
});
test('bad or unavailable localStorage never blocks the composer',()=>{
  const previous=globalThis.localStorage;
  try {
    for(const stored of ['not json','null','[]','{}','{"images":99,"duration":999}']) {globalThis.localStorage={getItem:()=>stored};const d=loadVideoDraft('p1','默认','9:16');assert.equal(d.prompt,'默认');assert.equal(d.duration,4);}
    globalThis.localStorage={getItem(){throw new Error('denied');},setItem(){throw new Error('quota');}};
    assert.equal(loadVideoDraft('p1','默认','9:16').prompt,'默认');assert.equal(saveVideoDraft('p1',base),false);
  } finally {Object.defineProperty(globalThis,'localStorage',{value:previous,writable:true,configurable:true});}
});
test('draft storage is isolated per project and contains parameters only',()=>{
  const previous=globalThis.localStorage,entries=new Map();
  try {globalThis.localStorage={getItem:key=>entries.get(key),setItem:(key,value)=>entries.set(key,value)};saveVideoDraft('p1',base);saveVideoDraft('p2',{...base,prompt:'另一个项目'});assert.equal(loadVideoDraft('p1','','16:9').prompt,'湖泊');assert.equal(loadVideoDraft('p2','','16:9').prompt,'另一个项目');assert.deepEqual(Object.keys(JSON.parse(entries.get('frameforge:video-draft:p1'))).sort(),Object.keys(base).sort());}
  finally {Object.defineProperty(globalThis,'localStorage',{value:previous,writable:true,configurable:true});}
});
test('restoring a task is pure: no fetch, localStorage write or automatic generation',()=>{
  const previousFetch=globalThis.fetch,previousStorage=globalThis.localStorage;let called=0;
  try {globalThis.fetch=()=>{called++;throw new Error('unexpected generation');};globalThis.localStorage={setItem(){called++;}};const old=task({videos:['asset://v/hash'],duration_sec:4});const before=JSON.stringify(old);taskVideoDraft(old,'','16:9');assert.equal(called,0);assert.equal(JSON.stringify(old),before);}
  finally {globalThis.fetch=previousFetch;Object.defineProperty(globalThis,'localStorage',{value:previousStorage,writable:true,configurable:true});}
});
test('retry/poll arrival order never promotes older tasks to newest version',()=>{
  const older={...task({}),id:'a',created_at:'2026-11-19T23:59:00Z'},newer={...task({}),id:'b',created_at:'2026-11-20T01:00:00Z'};
  assert.deepEqual(sortVideoVersions([older,newer]).map(t=>t.id),['b','a']);
  const retried={...older,status:'running',attempt:2};assert.deepEqual(sortVideoVersions([retried,newer]).map(t=>t.id),['b','a']);
  assert.deepEqual(sortVideoVersions([{...newer,id:'c'},newer]).map(t=>t.id),['b','c']);assert.equal(older.status,'completed');
});
