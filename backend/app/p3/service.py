from __future__ import annotations

import datetime as dt
import asyncio
import os
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from .domain import GenerationTaskCreate
from .providers import ProviderError, provider_for
from .repository import connect, ident, stable_key, task_payload, submission_uncertain, image_not_dispatched
from ..p2.repository import json_dump, json_load, now
from ..workspace import read_settings, GenerationSettings
from .connection import validate_quote, credential_id
from .ningke import credential, normalize
from .references import prepare_references
from .visual_binding import bind_parameters, validate_task_binding, freeze_source_shot

_refresh_locks: dict[str, asyncio.Lock] = {}
RECONCILIATION_ERROR = {'code': 'RECONCILIATION_REQUIRED', 'message': '原订单可能已受理但未保存任务号；请核对原订单，禁止再次提交生成'}


def _utc(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace('Z', '+00:00'))


def _validate_execution_approval(db, row, parameters):
    """Caller holds the write transaction; never performs an external request."""
    if row['kind'] == 'image' and row['mode'] == 'real':
        from ..image_generation.policy import validate_execution
        return validate_execution(db, row, parameters)
    project = db.execute('SELECT status,revision FROM projects WHERE id=?', (row['project_id'],)).fetchone()
    if (project is None or project['status'] != 'ready_for_generation'
            or parameters.get('project_revision') != project['revision']):
        raise HTTPException(409, '项目内容或审批已变化，请重新审核并估价')
    approved = db.execute("SELECT 1 FROM approvals a JOIN shot_versions v ON v.id=a.target_version_id WHERE a.project_id=? AND a.target_type='storyboard' AND a.decision='approved' AND v.project_revision=? LIMIT 1",
                          (row['project_id'], project['revision'])).fetchone()
    if approved is None:
        raise HTTPException(409, '当前项目没有已批准的版本化分镜')
    validate_task_binding(db, row['project_id'], parameters)


class GenerationTaskService:
    async def create(self, project_id: str, body: GenerationTaskCreate) -> tuple[dict[str, Any], bool]:
        if body.mode == 'real' and body.kind == 'image':
            raise HTTPException(422, '图片生成请使用 visual-assets/image-quotes 与 image-tasks 确认流程')
        if body.mode == 'real' and (not credential() or not body.confirm_paid or not body.quote_id):
            raise HTTPException(409, '视频服务暂不可用，或尚未完成本次费用确认')
        try:
            provider = provider_for(body.mode)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        with connect() as db:
            # Acquire the writer before the first approval/revision read. Binding
            # resolution and both task/ledger inserts share this admission point.
            # All provider estimate/submit calls remain outside this transaction.
            db.execute('BEGIN IMMEDIATE')
            project = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
            if project is None:
                raise HTTPException(404, '项目不存在')
            # Local preview defaults (e.g. 720P) are not H3 defaults. Quote and
            # submit must normalize exactly the same model input.
            defaults = read_settings(db, project_id) if body.mode == 'dry_run' else {}
            parameters = {**defaults, 'aspect_ratio': project['aspect_ratio'], **body.parameters, 'project_revision': project['revision']}
            if body.mode == 'dry_run' and body.kind == 'video':
                try:
                    GenerationSettings(**parameters)
                except ValueError as error:
                    raise HTTPException(422, '本地样片参数无效：时长 1–8 秒，清晰度 360P / 480P / 720P') from error
            if project['status'] != 'ready_for_generation':
                raise HTTPException(409, '必须完成剧本、角色/场景和分镜人工审批后才能创建生成任务')
            approved = db.execute("SELECT 1 FROM approvals a JOIN shot_versions v ON v.id=a.target_version_id WHERE a.project_id=? AND a.target_type='storyboard' AND a.decision='approved' AND v.project_revision=? LIMIT 1", (project_id, project['revision'])).fetchone()
            if approved is None:
                raise HTTPException(409, '当前项目没有已批准的版本化分镜')
            if '_source_shot' in body.parameters:
                raise HTTPException(422, '镜头来源由服务端冻结，不能由客户端指定')
            source_shot = freeze_source_shot(db, project_id, parameters)
            if body.shot_version_id and (not source_shot or body.shot_version_id != source_shot['shot_version_id']):
                raise HTTPException(409, '镜头版本不匹配，请重新载入当前镜头')
            if body.mode == 'real':
                try:
                    parameters = bind_parameters(project_id, parameters, db=db)
                    parameters = prepare_references(project_id, parameters)
                    price = validate_quote(body.quote_id, project_id, project['revision'], parameters, body.confirm_paid, body.max_cost_rmb)
                except ProviderError as error:
                    raise HTTPException(422, str(error)) from error
                # Keep only the validated model input, never arbitrary credentials or client extras.
                normalized = normalize(parameters)
                visual_binding = parameters.get('visual_binding')
                parameters = {**normalized['params'], 'duration_sec': int(normalized['params']['duration']), 'prompt': normalized['prompt'],
                              'project_revision': project['revision'], '_credential_id': credential_id(), '_project_id': project_id,
                              '_price': {k: price[k] for k in ('estimated_rmb', 'maximum_rmb', 'currency')}, '_order': body.quote_id}
                if visual_binding:
                    parameters['_visual_binding'] = visual_binding
                # normalize() expects both first/last images before adapting the wire format.
                if parameters.get('end_image_url'):
                    parameters['images'] = [*parameters['images'], parameters.pop('end_image_url')]
            if source_shot:
                parameters['_source_shot'] = source_shot
                parameters['shot_id'] = source_shot['shot_id']
            body = body.model_copy(update={'parameters': parameters, 'shot_version_id': source_shot['shot_version_id'] if source_shot else None})
            # A confirmed quote represents one order even if callers change a custom key.
            key = (stable_key(project_id, body.kind, None, body.mode, {'quote_id': body.quote_id}) if body.mode == 'real'
                   else body.idempotency_key or stable_key(project_id, body.kind, body.shot_version_id, body.mode, body.parameters))
            existing = db.execute('SELECT * FROM generation_tasks WHERE idempotency_key=?', (key,)).fetchone()
            if existing:
                if existing['project_id'] != project_id:
                    raise HTTPException(409, '幂等键已属于其他项目')
                if body.mode == 'real' and json_load(existing['parameters_json'], {}) != body.parameters:
                    raise HTTPException(409, '幂等键对应另一份订单参数，不能覆盖')
                return task_payload(existing), False
            max_cost = float(os.environ.get('FRAMEFORGE_MAX_ESTIMATED_COST_USD', '0') or 0)
            if body.estimated_cost_usd > max_cost:
                raise HTTPException(409, f'预计成本 ${body.estimated_cost_usd:.2f} 超过项目预算 ${max_cost:.2f}')
            task_id = ident(); timestamp = now()
            db.execute('''INSERT INTO generation_tasks(id,project_id,shot_version_id,kind,mode,provider,idempotency_key,status,estimated_cost_usd,provider_job_id,request_id,parameters_json,error_json,attempt,max_attempts,lease_until,created_at,updated_at,submission_phase)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (task_id, project_id, body.shot_version_id, body.kind, body.mode, provider.name, key, 'queued', body.estimated_cost_usd, None, None, json_dump(body.parameters), '[]', 0, body.max_attempts, None, timestamp, timestamp, 'not_started'))
            db.execute('''INSERT INTO usage_ledger(id,project_id,task_id,provider,estimated_cost_usd,actual_cost_usd,status,created_at)
                          VALUES(?,?,?,?,?,?,?,?)''', (ident(), project_id, task_id, provider.name, body.estimated_cost_usd, 0, 'queued', timestamp))
        return await self._execute(task_id, provider), True

    async def retry(self, project_id: str, task_id: str) -> dict[str, Any]:
        with connect() as db:
            row = db.execute('SELECT * FROM generation_tasks WHERE id=? AND project_id=?', (task_id, project_id)).fetchone()
            if row is None:
                raise HTTPException(404, '生成任务不存在')
            if row['status'] == 'reconciliation_required' or submission_uncertain(row):
                raise HTTPException(409, 'RECONCILIATION_REQUIRED：原订单受理情况未知，禁止重新提交，请核对原订单')
            if row['status'] not in {'retryable_failed', 'failed'}:
                raise HTTPException(409, f"当前任务状态 {row['status']} 不允许重试")
            if row['attempt'] >= row['max_attempts']:
                raise HTTPException(409, '已达到最大重试次数')
            project = db.execute('SELECT status,revision FROM projects WHERE id=?', (project_id,)).fetchone()
            parameters = json_load(row['parameters_json'], {})
            if row['kind'] != 'image' and (project['status'] != 'ready_for_generation' or parameters.get('project_revision', project['revision']) != project['revision']):
                raise HTTPException(409, '项目内容或审批已变化；请确认新版本后创建新任务')
            mode = row['mode']
            provider_job_id = row['provider_job_id']
        if mode == 'real' and parameters.get('_credential_id') != credential_id():
            raise HTTPException(409, '原任务服务暂不可用，请稍后恢复')
        if mode == 'real' and not provider_job_id and row['status'] == 'failed' and not image_not_dispatched(row):
            raise HTTPException(409, '该订单已明确失败；请重新估价并确认新订单')
        try:
            provider = provider_for(mode, 'image', row['provider']) if row['kind'] == 'image' and mode == 'real' else provider_for(mode)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if provider_job_id:
            last_error = (json_load(row['error_json'], []) or [{}])[-1].get('code')
            delivery_error = last_error in {'UNSAFE_ARTIFACT_URL', 'DOWNLOAD_DNS_ERROR', 'DOWNLOAD_FAILED', 'INVALID_VIDEO', 'ARTIFACT_TOO_LARGE', 'ARTIFACT_INVALID', 'IMAGE_RESULT_MISSING'}
            if row['status'] == 'failed' and not delivery_error:
                raise HTTPException(409, '远端终态失败不能作为原订单重试；请重新估价')
            with connect() as db:
                db.execute("UPDATE generation_tasks SET status='submitted',attempt=attempt+1 WHERE id=?", (task_id,))
            return await self.refresh(project_id, task_id)
        return await self._execute(task_id, provider)

    async def recover(self, project_id: str | None = None, age_seconds: int | None = None) -> list[dict[str, Any]]:
        threshold = int(age_seconds if age_seconds is not None else os.environ.get('FRAMEFORGE_TASK_RECOVERY_AGE_SECONDS', '300'))
        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=threshold)
        recovered: list[dict[str, Any]] = []
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            query = "SELECT * FROM generation_tasks WHERE (status IN ('queued','running','submitted') OR (mode='real' AND status='retryable_failed'))"
            params: tuple[Any, ...] = ()
            if project_id:
                query += ' AND project_id=?'
                params = (project_id,)
            for row in db.execute(query, params).fetchall():
                if row['status'] == 'retryable_failed' and not submission_uncertain(row):
                    continue
                if _utc(row['updated_at']) > cutoff:
                    continue
                if row['mode'] == 'real' and row['provider_job_id']:
                    # A slow gateway is not a failed job. Resume polling, never resubmit.
                    db.execute("UPDATE generation_tasks SET status='submitted',submission_phase='accepted',lease_until=NULL WHERE id=?", (row['id'],))
                    db.execute("UPDATE usage_ledger SET status='submitted' WHERE task_id=?", (row['id'],))
                    recovered.append(task_payload(db.execute('SELECT * FROM generation_tasks WHERE id=?', (row['id'],)).fetchone()))
                    continue
                uncertain = submission_uncertain(row)
                status = 'reconciliation_required' if uncertain else 'retryable_failed'
                error = RECONCILIATION_ERROR if uncertain else {'code': 'RECOVERED_AFTER_RESTART', 'message': '尚未提交的任务已恢复，等待用户明确重试'}
                errors = json_load(row['error_json'], []) + [error]
                db.execute('UPDATE generation_tasks SET status=?,error_json=?,lease_until=?,updated_at=? WHERE id=?', (status, json_dump(errors), None, now(), row['id']))
                db.execute('UPDATE usage_ledger SET status=? WHERE task_id=?', (status, row['id']))
                recovered.append(task_payload(db.execute('SELECT * FROM generation_tasks WHERE id=?', (row['id'],)).fetchone()))
        return recovered

    async def list(self, project_id: str) -> list[dict[str, Any]]:
        with connect() as db:
            if db.execute('SELECT 1 FROM projects WHERE id=?', (project_id,)).fetchone() is None:
                raise HTTPException(404, '项目不存在')
            return [task_payload(row) for row in db.execute('SELECT * FROM generation_tasks WHERE project_id=? ORDER BY created_at DESC', (project_id,)).fetchall()]

    async def get(self, project_id: str, task_id: str) -> dict[str, Any]:
        with connect() as db:
            row = db.execute('SELECT * FROM generation_tasks WHERE id=? AND project_id=?', (task_id, project_id)).fetchone()
            if row is None:
                raise HTTPException(404, '生成任务不存在')
            return task_payload(row)

    async def refresh(self, project_id: str, task_id: str) -> dict[str, Any]:
        lock = _refresh_locks.setdefault(task_id, asyncio.Lock())
        async with lock:
            return await self._refresh(project_id, task_id)

    async def _refresh(self, project_id: str, task_id: str) -> dict[str, Any]:
        with connect() as db:
            row = db.execute('SELECT * FROM generation_tasks WHERE id=? AND project_id=?', (task_id, project_id)).fetchone()
            if row is None:
                raise HTTPException(404, '生成任务不存在')
            if row['status'] not in {'submitted', 'running'} or not row['provider_job_id']:
                return task_payload(row)
            provider = provider_for(row['mode'], 'image', row['provider']) if row['kind'] == 'image' and row['mode'] == 'real' else provider_for(row['mode'])
            provider_job_id = row['provider_job_id']
            if row['mode'] == 'real' and json_load(row['parameters_json'], {}).get('_credential_id') != credential_id():
                raise HTTPException(409, '原任务服务暂不可用，请稍后恢复')
        try:
            return await self._record_status(task_id, await provider.status(provider_job_id))
        except ProviderError as error:
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                current = db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone()
                if current['kind'] == 'image' and current['status'] == 'completed':
                    return task_payload(current)  # A late polling failure cannot revoke a delivered asset.
                errors = (json_load(current['error_json'], []) + [{'code': error.code, 'message': str(error), 'transient': error.transient, 'attempt': current['attempt']}])[-20:]
                status = 'submitted' if error.transient and current['provider_job_id'] else 'failed'
                db.execute('UPDATE generation_tasks SET status=?,error_json=?,lease_until=?,updated_at=? WHERE id=?', (status, json_dump(errors), None, now(), task_id))
                db.execute('UPDATE usage_ledger SET status=? WHERE task_id=?', (status, task_id))
                return task_payload(db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone())

    async def _execute(self, task_id: str, provider: Any) -> dict[str, Any]:
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone()
            if row is None:
                raise HTTPException(404, '生成任务不存在')
            if row['status'] not in {'queued', 'retryable_failed', 'failed'}:
                return task_payload(row)
            if row['mode'] == 'real' and row['provider_job_id']:
                return task_payload(row)  # Accepted orders are polled, never submitted again.
            if submission_uncertain(row):
                errors = json_load(row['error_json'], []) + [RECONCILIATION_ERROR]
                db.execute("UPDATE generation_tasks SET status='reconciliation_required',error_json=?,lease_until=NULL,updated_at=? WHERE id=?", (json_dump(errors), now(), task_id))
                db.execute("UPDATE usage_ledger SET status='reconciliation_required' WHERE task_id=?", (task_id,))
                return task_payload(db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone())
            if row['attempt'] >= row['max_attempts']:
                raise HTTPException(409, '已达到最大重试次数')
            parameters = json_load(row['parameters_json'], {})
            if row['mode'] == 'real':
                try:
                    _validate_execution_approval(db, row, parameters)
                except HTTPException as error:
                    errors = json_load(row['error_json'], []) + [{'code': 'APPROVAL_CHANGED', 'message': str(error.detail), 'transient': False, 'attempt': row['attempt']}]
                    db.execute("UPDATE generation_tasks SET status='failed',error_json=?,lease_until=NULL,updated_at=? WHERE id=?", (json_dump(errors), now(), task_id))
                    db.execute("UPDATE usage_ledger SET status='failed' WHERE task_id=?", (task_id,))
                    return task_payload(db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone())
            attempt = row['attempt'] + 1
            lease_until = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=10)).isoformat(timespec='seconds')
            claimed = db.execute("UPDATE generation_tasks SET status=?,attempt=?,lease_until=?,updated_at=?,submission_phase='not_started' WHERE id=? AND status IN ('queued','retryable_failed','failed') AND attempt=?", ('running', attempt, lease_until, now(), task_id, row['attempt']))
            if not claimed.rowcount:
                return task_payload(db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone())
            key = row['idempotency_key']
            kind = row['kind']
        try:
            if row['mode'] == 'real':
                provider._key_override = credential()
                if parameters.get('_credential_id') != credential_id():
                    raise ProviderError('原任务服务暂不可用，请稍后恢复', transient=True, code='CONNECTION_REQUIRED')
                # Only proven pre-submit attempts reach here. Recheck price after
                # restart as well; quote caches are intentionally process-local.
                current_price = await provider.estimate(parameters)
                if current_price['maximum_rmb'] > parameters['_price']['maximum_rmb']:
                    raise ProviderError('实时价格已上涨，未提交；请重新估价确认', code='QUOTE_PRICE_INCREASED')
                if kind == 'image':
                    await provider.prepare(parameters)
                # Estimation awaits a network response. Revalidate after that gap,
                # release the lock, then submit only the frozen input. Later edits
                # do not rewrite an already authorized in-flight order.
                try:
                    with connect() as db:
                        db.execute('BEGIN IMMEDIATE')
                        current = db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone()
                        if current['attempt'] != attempt or current['status'] != 'running':
                            return task_payload(current)
                        _validate_execution_approval(db, row, parameters)
                        # Durable uncertainty boundary BEFORE calling the provider.
                        # A killed process cannot prove whether the request arrived.
                        db.execute("UPDATE generation_tasks SET submission_phase='dispatching',updated_at=? WHERE id=?", (now(), task_id))
                except HTTPException as error:
                    raise ProviderError(str(error.detail), code='APPROVAL_CHANGED') from error
            result = await provider.submit(kind, parameters, key, attempt)
            return await self._record_status(task_id, result)
        except ProviderError as error:
            with connect() as db:
                current = db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone()
                if current['attempt'] != attempt:
                    return task_payload(current)
                errors = json_load(current['error_json'], []) + [{'code': error.code, 'message': str(error), 'transient': error.transient, 'attempt': current['attempt']}]
                status = 'retryable_failed' if error.transient and current['attempt'] < current['max_attempts'] else 'failed'
                if submission_uncertain(current):
                    status = 'reconciliation_required'
                    errors.append(RECONCILIATION_ERROR)
                db.execute('UPDATE generation_tasks SET status=?,error_json=?,lease_until=?,updated_at=? WHERE id=?', (status, json_dump(errors), None, now(), task_id))
                db.execute('UPDATE usage_ledger SET status=? WHERE task_id=?', (status, task_id))
                return task_payload(db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone())
        except Exception as error:
            with connect() as db:
                current = db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone()
                if current['attempt'] != attempt:
                    return task_payload(current)
                errors = json_load(current['error_json'], []) + [{'code': type(error).__name__, 'message': '任务处理异常，请查看本地诊断记录；未标记成功', 'attempt': current['attempt']}]
                status = 'reconciliation_required' if submission_uncertain(current) else 'failed'
                if status == 'reconciliation_required':
                    errors.append(RECONCILIATION_ERROR)
                db.execute('UPDATE generation_tasks SET status=?,error_json=?,lease_until=?,updated_at=? WHERE id=?', (status, json_dump(errors), None, now(), task_id))
                db.execute('UPDATE usage_ledger SET status=? WHERE task_id=?', (status, task_id))
                return task_payload(db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone())

    async def _record_status(self, task_id: str, result: dict[str, Any]) -> dict[str, Any]:
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone()
            if row['kind'] == 'image' and row['mode'] == 'real':
                if row['status'] == 'completed':
                    return task_payload(row)  # Monotonic delivery across concurrent pollers/processes.
                from ..image_generation.application import record_result
                result = record_result(db, row, result)
            status = result.get('status', 'failed')
            db.execute('UPDATE generation_tasks SET status=?,provider_job_id=COALESCE(?,provider_job_id),request_id=COALESCE(?,request_id),result_json=?,lease_until=?,updated_at=? WHERE id=?', (status, result.get('provider_job_id'), result.get('request_id'), json_dump(result.get('result', {})), None, now(), task_id))
            db.execute("UPDATE generation_tasks SET submission_phase='accepted' WHERE id=? AND provider_job_id IS NOT NULL", (task_id,))
            current = db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone()
            db.execute('UPDATE usage_ledger SET status=?,actual_cost_usd=? WHERE task_id=?', (status, None if current['mode'] == 'real' else 0, task_id))
            if result.get('error_code'):
                errors = json_load(current['error_json'], []) + [{'code': result['error_code'], 'message': result['message']}]
                db.execute('UPDATE generation_tasks SET error_json=? WHERE id=?', (json_dump(errors), task_id))
            artifact = result.get('result') or {}
            artifact_url = artifact.get('artifact_url')
            if artifact_url and status in {'dry_run', 'completed', 'succeeded'}:
                existing_asset = db.execute('SELECT 1 FROM assets WHERE project_id=? AND url=?', (row_project_id := db.execute('SELECT project_id FROM generation_tasks WHERE id=?', (task_id,)).fetchone()['project_id'], artifact_url)).fetchone()
                if existing_asset is None:
                    media_path = Path(os.environ.get('FRAMEFORGE_DATA', str(Path(__file__).resolve().parents[3] / 'data'))) / 'media' / artifact_url.removeprefix('/media/')
                    db.execute('INSERT INTO assets(id,project_id,filename,media_type,url,size_bytes,created_at) VALUES(?,?,?,?,?,?,?)', (ident(), row_project_id, artifact.get('artifact_filename', 'generated-video.mp4'), artifact.get('media_type', 'video/mp4'), artifact_url, media_path.stat().st_size if media_path.exists() else 0, now()))
            payload = task_payload(db.execute('SELECT * FROM generation_tasks WHERE id=?', (task_id,)).fetchone())
            if result.get('message'):
                payload['message'] = result['message']
            return payload


def recover_stale_tasks() -> None:
    """Single-process startup: all previous leases are orphaned, even recent ones.

    Mark uncertain submissions recoverable without calling a provider. Accepted
    remote jobs retain their ID and resume polling through the monitor.
    """
    import asyncio
    asyncio.run(GenerationTaskService().recover(age_seconds=0))
