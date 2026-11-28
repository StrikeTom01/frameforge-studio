from __future__ import annotations

import json
import time
import asyncio
from contextlib import suppress
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from .domain import ApprovalCreate, RunCreate, StudioGraphState
from .graph import build_graph
from .providers import provider_for
from .operations import RecordedProvider, init_schema as init_operations
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from .repository import DATA_DIR
from .repository import connect, ensure_legacy_snapshot, ident, json_dump, json_load, latest_version, now, row_dict, rows


class WorkflowService:
    async def start(self, project_id: str, body: RunCreate) -> dict[str, Any]:
        try:
            provider = provider_for(body.mode)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            project = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
            if project is None:
                raise HTTPException(404, '项目不存在')
            ensure_legacy_snapshot(db, project_id)
            run_id = body.run_id or ident()
            existing = db.execute('SELECT * FROM workflow_runs WHERE id=?', (run_id,)).fetchone()
            if existing:
                if existing['project_id'] != project_id:
                    raise HTTPException(409, 'run_id 已属于其他项目')
                return self._payload(existing)
            db.execute('UPDATE projects SET revision=revision+1,updated_at=? WHERE id=?', (now(), project_id))
            project = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
            state: StudioGraphState = {'project_id': project_id, 'run_id': run_id, 'project_revision': project['revision'], 'brief': {'title': project['title'], 'concept': project['concept'], 'genre': project['genre'], 'visual_style': project['visual_style'], 'aspect_ratio': project['aspect_ratio']}, 'current_node': 'script', 'pending_approval': None, 'completed_nodes': [], 'errors': [], 'provider_mode': body.mode}
            timestamp = now()
            db.execute('''INSERT INTO workflow_runs(id,project_id,thread_id,input_revision,mode,status,current_node,state_json,error_json,created_at,updated_at)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?)''', (run_id, project_id, run_id, project['revision'], body.mode, 'queued', 'script', json_dump(state), '[]', timestamp, timestamp))
        return await self._execute(run_id, provider)

    async def resume(self, run_id: str) -> dict[str, Any]:
        with connect() as db:
            row = db.execute('SELECT * FROM workflow_runs WHERE id=?', (run_id,)).fetchone()
            if row is None:
                raise HTTPException(404, '工作流运行不存在')
            current = db.execute('SELECT revision FROM projects WHERE id=?', (row['project_id'],)).fetchone()
            if current['revision'] != row['input_revision']:
                raise HTTPException(409, '项目内容已修改；旧工作流已失效，请重新启动')
            expired_running = row['status'] == 'running' and (datetime.now(timezone.utc)-datetime.fromisoformat(row['updated_at'])).total_seconds() > 300
            if row['status'] not in {'queued', 'needs_revision', 'failed'} and not expired_running:
                if row['status'] == 'succeeded':
                    return self._payload(row)
                raise HTTPException(409, '当前运行不在可恢复状态')
            state = json_load(row['state_json'], {})
            mode = row['mode']
        try:
            provider = provider_for(mode)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return await self._execute(run_id, provider, state)

    async def approve(self, body: ApprovalCreate) -> dict[str, Any]:
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            run = db.execute('SELECT * FROM workflow_runs WHERE id=?', (body.run_id,)).fetchone()
            if run is None:
                raise HTTPException(404, '工作流运行不存在')
            existing = db.execute('SELECT * FROM approvals WHERE run_id=? AND target_type=? AND target_version_id=? AND decision=?', (body.run_id, body.target_type, body.target_version_id, body.decision)).fetchone()
            if existing:
                return {'approval': dict(existing), 'run': self._payload(run)}
            current = db.execute('SELECT revision FROM projects WHERE id=?', (run['project_id'],)).fetchone()
            if current['revision'] != run['input_revision']:
                raise HTTPException(409, '项目内容已修改；不能批准旧版本，请重新启动工作流')
            state = json_load(run['state_json'], {})
            pending = state.get('pending_approval') or {}
            if pending.get('target_type') != body.target_type or pending.get('target_version_id') != body.target_version_id:
                raise HTTPException(409, '审批目标不是当前有效版本，或运行已推进')
            approval_id = ident()
            db.execute('''INSERT INTO approvals(id,project_id,run_id,target_type,target_version_id,decision,reason,created_at)
                          VALUES(?,?,?,?,?,?,?,?)''', (approval_id, run['project_id'], body.run_id, body.target_type, body.target_version_id, body.decision, body.reason, now()))
            state['pending_approval'] = None
            state['current_node'] = {'script': 'design', 'design': 'storyboard', 'storyboard': 'done'}.get(body.target_type, body.target_type) if body.decision == 'approved' else body.target_type
            if body.decision == 'rejected':
                state['generation_epoch'] = state.get('generation_epoch', 0) + 1
                if body.target_type == 'script':
                    state.pop('script_version_id', None); state.pop('script_result', None); state.pop('script_text', None)
                elif body.target_type == 'design':
                    state.pop('design_version_id', None); state.pop('design_result', None)
                elif body.target_type == 'storyboard':
                    state.pop('shot_version_ids', None); state.pop('storyboard_result', None)
            status = 'queued'
            db.execute('UPDATE workflow_runs SET status=?,current_node=?,state_json=?,updated_at=? WHERE id=?', (status, state['current_node'], json_dump(state), now(), body.run_id))
            if body.target_type == 'script' and body.decision == 'approved':
                db.execute('UPDATE projects SET status=?,updated_at=? WHERE id=?', ('design_review', now(), run['project_id']))
            elif body.target_type == 'design' and body.decision == 'approved':
                db.execute('UPDATE projects SET status=?,updated_at=? WHERE id=?', ('storyboard_review', now(), run['project_id']))
            elif body.target_type == 'storyboard' and body.decision == 'approved':
                db.execute('UPDATE projects SET status=?,updated_at=? WHERE id=?', ('ready_for_generation', now(), run['project_id']))
            return {'approval': {'id': approval_id, 'project_id': run['project_id'], 'run_id': body.run_id, 'target_type': body.target_type, 'target_version_id': body.target_version_id, 'decision': body.decision, 'reason': body.reason}, 'run': self._payload(db.execute('SELECT * FROM workflow_runs WHERE id=?', (body.run_id,)).fetchone())}

    async def versions(self, project_id: str) -> dict[str, Any]:
        with connect() as db:
            project = db.execute('SELECT id FROM projects WHERE id=?', (project_id,)).fetchone()
            if project is None: raise HTTPException(404, '项目不存在')
            ensure_legacy_snapshot(db, project_id)
            result: dict[str, Any] = {}
            for table in ('script_versions', 'character_versions', 'scene_versions', 'design_versions', 'shot_versions', 'approvals', 'workflow_runs'):
                order = 'created_at, version' if table.endswith('_versions') else 'created_at'
                result[table] = rows(db.execute(f'SELECT * FROM {table} WHERE project_id=? ORDER BY {order}', (project_id,)).fetchall())
            for item in result['character_versions'] + result['scene_versions']:
                item['data'] = json_load(item.pop('data_json'), {})
            for item in result['design_versions']:
                item['character_version_ids'] = json_load(item.pop('character_version_ids_json'), [])
                item['scene_version_ids'] = json_load(item.pop('scene_version_ids_json'), [])
            for item in result['shot_versions']:
                item['data'] = json_load(item.pop('data_json'), {})
            return result

    async def designs(self, project_id: str) -> dict[str, Any]:
        versions = await self.versions(project_id)
        return {'characters': versions['character_versions'], 'scenes': versions['scene_versions'], 'design_versions': versions['design_versions']}

    async def get_run(self, run_id: str) -> dict[str, Any]:
        with connect() as db:
            row = db.execute('SELECT * FROM workflow_runs WHERE id=?', (run_id,)).fetchone()
            if row is None: raise HTTPException(404, '工作流运行不存在')
            return self._payload(row)

    async def _execute(self, run_id: str, provider: Any, supplied_state: dict[str, Any] | None = None) -> dict[str, Any]:
        init_operations()
        token = ident()
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            run = db.execute('SELECT * FROM workflow_runs WHERE id=?', (run_id,)).fetchone()
            if run['status'] == 'running' and (datetime.now(timezone.utc)-datetime.fromisoformat(run['updated_at'])).total_seconds() <= 300:
                raise HTTPException(409, '此运行仍在执行，请查询原运行，不要重复启动')
            if run['status'] not in {'queued', 'needs_revision', 'failed', 'running'}:
                raise HTTPException(409, '此运行已推进，请重新读取状态')
            state = supplied_state or json_load(run['state_json'], {})
            project = db.execute('SELECT revision FROM projects WHERE id=?', (run['project_id'],)).fetchone()
            if project['revision'] != run['input_revision']:
                raise HTTPException(409, '项目版本已变化，不能恢复旧输入')
            db.execute('UPDATE workflow_runs SET status=?,updated_at=?,execution_token=? WHERE id=?', ('running', now(), token, run_id))
        started = time.perf_counter()

        async def heartbeat():
            while True:
                await asyncio.sleep(30)
                with connect() as db:
                    db.execute("UPDATE workflow_runs SET updated_at=? WHERE id=? AND execution_token=? AND status='running'", (now(), run_id, token))

        lease_heartbeat = asyncio.create_task(heartbeat())

        def persist(node: str, checkpoint: StudioGraphState) -> None:
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                owner = db.execute('SELECT execution_token FROM workflow_runs WHERE id=?', (run_id,)).fetchone()
                if owner['execution_token'] != token:
                    raise HTTPException(409, '运行已由其他执行器接管，迟到结果未写入当前状态')
                db.execute('''INSERT INTO workflow_checkpoints(id,run_id,node,state_json,created_at) VALUES(?,?,?,?,?)
                              ON CONFLICT(run_id,node) DO UPDATE SET state_json=excluded.state_json, created_at=excluded.created_at''', (ident(), run_id, node, json_dump(checkpoint), now()))
                db.execute('INSERT INTO workflow_traces(id,project_id,run_id,node,input_revision,provider_mode,status,duration_ms,error_code,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)', (ident(), checkpoint['project_id'], run_id, node, checkpoint['project_revision'], provider.mode, 'checkpoint', 0, None, now()))

        try:
            recorded = RecordedProvider(provider, run_id, state.get('generation_epoch', 0))
            async with AsyncSqliteSaver.from_conn_string(str(DATA_DIR / 'langgraph.sqlite3')) as saver:
                graph = build_graph(recorded, persist, checkpointer=saver)
                result = await graph.ainvoke(state, {'configurable': {'thread_id': run_id}})
            if result.get('errors'):
                raise ValueError('; '.join(item['message'] for item in result['errors']))
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                owner = db.execute('SELECT execution_token FROM workflow_runs WHERE id=?', (run_id,)).fetchone()
                if owner['execution_token'] != token:
                    raise HTTPException(409, '运行已由其他执行器接管，迟到结果未写入当前状态')
                current = db.execute('SELECT revision FROM projects WHERE id=?', (result['project_id'],)).fetchone()
                if current is None or current['revision'] != result['project_revision']:
                    raise HTTPException(409, '生成期间内容已修改；结果保留在运行记录，未覆盖当前内容')
                result = self._materialize(db, run_id, result)
                status = 'waiting_approval' if result.get('pending_approval') else ('succeeded' if result.get('current_node') == 'done' else 'running')
                db.execute('UPDATE workflow_runs SET status=?,current_node=?,state_json=?,updated_at=? WHERE id=?', (status, result.get('current_node', 'unknown'), json_dump(result), now(), run_id))
                db.execute('INSERT INTO workflow_traces(id,project_id,run_id,node,input_revision,provider_mode,status,duration_ms,error_code,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)', (ident(), result['project_id'], run_id, result.get('current_node', 'unknown'), result['project_revision'], provider.mode, status, int((time.perf_counter() - started) * 1000), None, now()))
                return self._payload(db.execute('SELECT * FROM workflow_runs WHERE id=?', (run_id,)).fetchone())
        except Exception as error:
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                run = db.execute('SELECT * FROM workflow_runs WHERE id=?', (run_id,)).fetchone()
                if run['execution_token'] != token:
                    raise HTTPException(409, '运行已由其他执行器接管，请查询当前运行') from error
                errors = json_load(run['error_json'], []) + [{'code': type(error).__name__, 'message': str(error)}]
                db.execute('UPDATE workflow_runs SET status=?,error_json=?,updated_at=? WHERE id=?', ('failed', json_dump(errors), now(), run_id))
                db.execute('INSERT INTO workflow_traces(id,project_id,run_id,node,input_revision,provider_mode,status,duration_ms,error_code,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)', (ident(), run['project_id'], run_id, run['current_node'], run['input_revision'], provider.mode, 'failed', int((time.perf_counter() - started) * 1000), type(error).__name__, now()))
            if isinstance(error, HTTPException):
                raise
            raise HTTPException(502, f'工作流节点失败：{error}')
        finally:
            lease_heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await lease_heartbeat

    def _materialize(self, db: Any, run_id: str, state: dict[str, Any]) -> dict[str, Any]:
        project_id = state['project_id']
        project = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
        mode = state.get('provider_mode', 'mock')
        pending = state.get('pending_approval') or {}
        if state.get('script_result') and not state.get('script_version_id'):
            version = latest_version(db, 'script_versions', project_id) + 1
            version_id = ident()
            content = state['script_result']['content']
            db.execute('UPDATE projects SET script=?,status=?,updated_at=? WHERE id=?', (content, 'script_review', now(), project_id))
            db.execute('DELETE FROM shots WHERE project_id=?', (project_id,))
            db.execute('INSERT INTO script_versions(id,project_id,version,project_revision,content,source_mode,status,parent_id,created_at) VALUES(?,?,?,?,?,?,?,?,?)', (version_id, project_id, version, state['project_revision'], content, mode, 'pending_approval', state.get('script_version_id'), now()))
            state = {**state, 'script_version_id': version_id, 'script_text': content}
            pending = {**pending, 'target_version_id': version_id}
            state['pending_approval'] = pending
        if state.get('design_result') and not state.get('design_version_id'):
            db.execute('UPDATE projects SET status=?,updated_at=? WHERE id=?', ('design_review', now(), project_id))
            result = state['design_result']; version = latest_version(db, 'design_versions', project_id) + 1; char_ids = []; scene_ids = []
            for item in result.get('characters', []):
                cid = ident(); char_ids.append(cid); db.execute('INSERT INTO character_versions(id,project_id,version,project_revision,name,data_json,source_mode,created_at) VALUES(?,?,?,?,?,?,?,?)', (cid, project_id, version, state['project_revision'], item['name'], json_dump(item), mode, now()))
            for item in result.get('scenes', []):
                sid = ident(); scene_ids.append(sid); db.execute('INSERT INTO scene_versions(id,project_id,version,project_revision,name,data_json,source_mode,created_at) VALUES(?,?,?,?,?,?,?,?)', (sid, project_id, version, state['project_revision'], item['name'], json_dump(item), mode, now()))
            did = ident(); db.execute('INSERT INTO design_versions(id,project_id,version,project_revision,character_version_ids_json,scene_version_ids_json,source_mode,created_at) VALUES(?,?,?,?,?,?,?,?)', (did, project_id, version, state['project_revision'], json_dump(char_ids), json_dump(scene_ids), mode, now()))
            state = {**state, 'design_version_id': did, 'character_version_ids': char_ids, 'scene_version_ids': scene_ids}; pending = {**pending, 'target_version_id': did}; state['pending_approval'] = pending
        if state.get('storyboard_result') and not state.get('shot_version_ids'):
            version = latest_version(db, 'shot_versions', project_id) + 1; shot_ids = []
            db.execute('DELETE FROM shots WHERE project_id=?', (project_id,))
            for index, item in enumerate(state['storyboard_result'].get('shots', [])):
                shot_id = ident()
                db.execute('''INSERT INTO shots(id,project_id,sort_order,title,description,prompt,camera,duration_sec,status,created_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?)''', (shot_id, project_id, index + 1, item['title'], item.get('description', ''), item.get('prompt', ''), item.get('camera', ''), item.get('duration_sec', 5), 'draft', now()))
                sid = ident(); shot_ids.append(sid); db.execute('INSERT INTO shot_versions(id,project_id,version,project_revision,shot_id,data_json,source_mode,created_at) VALUES(?,?,?,?,?,?,?,?)', (sid, project_id, version, state['project_revision'], shot_id, json_dump(item), mode, now()))
            db.execute('UPDATE projects SET status=?,updated_at=? WHERE id=?', ('storyboard_review', now(), project_id))
            state = {**state, 'shot_version_ids': shot_ids}; pending = {**pending, 'target_version_id': shot_ids[0] if shot_ids else ident()}; state['pending_approval'] = pending
        return state

    @staticmethod
    def _payload(row: Any) -> dict[str, Any]:
        if row is None: return {}
        result = dict(row); result['state'] = json_load(result.pop('state_json', '{}'), {}); result['errors'] = json_load(result.pop('error_json', '[]'), []); return result
