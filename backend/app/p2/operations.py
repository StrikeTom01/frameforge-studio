"""Durable node invocation receipts; unknown external calls are never resubmitted."""
import hashlib
import json
from fastapi import HTTPException
from .repository import connect, now

def init_schema():
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS workflow_operations (
          id TEXT PRIMARY KEY, run_id TEXT NOT NULL, node TEXT NOT NULL, epoch INTEGER NOT NULL,
          input_digest TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL,
          result_json TEXT, error TEXT, updated_at TEXT NOT NULL)''')

class RecordedProvider:
    def __init__(self,provider,run_id,epoch):
        self.provider=provider;self.run_id=run_id;self.epoch=epoch;self.mode=provider.mode

    async def _call(self,node,*args):
        input_digest=hashlib.sha256(json.dumps(args,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        key=hashlib.sha256(f'{self.run_id}:{self.epoch}:{node}:{input_digest}'.encode()).hexdigest()
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT * FROM workflow_operations WHERE id=?',(key,)).fetchone()
            if old:
                if old['status']=='completed':return json.loads(old['result_json'])
                if self.mode!='mock':raise HTTPException(409,'原模型调用结果尚未确认，不能自动重复提交；请核对原请求后再决定是否另建生成')
            db.execute('''INSERT INTO workflow_operations VALUES(?,?,?,?,?,?,?,?,?,?)
              ON CONFLICT(id) DO UPDATE SET status='running',updated_at=excluded.updated_at''',
              (key,self.run_id,node,self.epoch,input_digest,self.mode,'running',None,None,now()))
        try:
            result=await getattr(self.provider,node)(*args)
            encoded=json.dumps(result,ensure_ascii=False,allow_nan=False)
            with connect() as db:db.execute("UPDATE workflow_operations SET status='completed',result_json=?,updated_at=? WHERE id=?",(encoded,now(),key))
            return result
        except Exception as error:
            with connect() as db:db.execute('UPDATE workflow_operations SET status=?,error=?,updated_at=? WHERE id=?',('failed' if self.mode=='mock' else 'reconciliation_required',type(error).__name__,now(),key))
            raise

    async def generate_script(self,brief):return await self._call('generate_script',brief)
    async def generate_design(self,brief,script):return await self._call('generate_design',brief,script)
    async def generate_storyboard(self,brief,script,design):return await self._call('generate_storyboard',brief,script,design)
