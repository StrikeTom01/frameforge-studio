"""Lease-isolated native checkpoints; a stale writer cannot publish a new head.

Every executor owns a distinct native thread. Recovery copies only a previously
published complete checkpoint, never mutable pending writes from an older lease.
Interrupted nodes safely replay through fenced durable node/order receipts.
"""
import asyncio
import sqlite3

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from .execution_repository import publish_checkpoint


class LeaseSqliteSaver(AsyncSqliteSaver):
    run_id: str
    lease_token: str

    async def aput(self,config,checkpoint,metadata,new_versions):
        saved=await super().aput(config,checkpoint,metadata,new_versions)
        publish_checkpoint(self.run_id,self.lease_token,saved['configurable']['thread_id'],saved['configurable']['checkpoint_id'])
        return saved


async def seed_checkpoint(path,source_thread,checkpoint_id,target_thread):
    if not source_thread or not checkpoint_id:return
    def copy():
        with sqlite3.connect(path,timeout=10) as db:
            db.execute('''INSERT INTO checkpoints(thread_id,checkpoint_ns,checkpoint_id,parent_checkpoint_id,type,checkpoint,metadata)
              SELECT ?,checkpoint_ns,checkpoint_id,NULL,type,checkpoint,metadata FROM checkpoints
              WHERE thread_id=? AND checkpoint_ns='' AND checkpoint_id=?''',(target_thread,source_thread,checkpoint_id))
    await asyncio.to_thread(copy)
