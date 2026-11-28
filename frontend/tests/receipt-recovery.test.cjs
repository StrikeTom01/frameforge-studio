const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),ts=require('typescript');
class HttpError extends Error{constructor(message,httpStatus){super(message);this.httpStatus=httpStatus;}}
const mod={exports:{}};
vm.runInNewContext(ts.transpileModule(fs.readFileSync(path.join(__dirname,'../src/api/receipt.ts'),'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText,{module:mod,exports:mod.exports,require:()=>({HttpError})});
const {submitWithReceipt}=mod.exports;
test('4xx with durable receipt recovers accepted order, never clears or resubmits',async()=>{
 let submits=0,clears=0;const original={id:'accepted-original'};
 const result=await submitWithReceipt(async()=>{submits++;throw new HttpError('conflict',409);},async()=>original,()=>clears++);
 assert.equal(result,original);assert.equal(submits,1);assert.equal(clears,0);
});
test('confirmed 4xx plus absent receipt releases the rejected intent',async()=>{
 let clears=0;const error=new HttpError('input changed',409);
 await assert.rejects(submitWithReceipt(async()=>{throw error;},async()=>{throw new HttpError('absent',404);},()=>clears++),e=>e===error);
 assert.equal(clears,1);
});
for(const error of [new Error('connection lost'),new HttpError('server failed after accepting',500)]){
 test(`uncertain ${error.message} preserves original intent regardless of absent-looking receipt`,async()=>{
  let reads=0,clears=0;await assert.rejects(submitWithReceipt(async()=>{throw error;},async()=>{reads++;throw new HttpError('absent',404);},()=>clears++),e=>e===error);
  assert.equal(reads,0);assert.equal(clears,0);
 });
}
test('failed receipt lookup after 4xx still retains intent',async()=>{
 let clears=0;await assert.rejects(submitWithReceipt(async()=>{throw new HttpError('conflict',409);},async()=>{throw new Error('network unavailable');},()=>clears++));assert.equal(clears,0);
});
