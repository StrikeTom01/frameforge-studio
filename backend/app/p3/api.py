import os

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .domain import GenerationTaskCreate
from .providers import MiniMaxVideoProvider, provider_for
from .service import GenerationTaskService
from .providers import ProviderError
from .ningke import credential
from .references import prepare_references
from .connection import require_local, issue_quote
from .repository import connect, stable_key, task_payload
from .visual_binding import bind_parameters

router = APIRouter()
service = GenerationTaskService()


@router.get('/providers/capabilities')
async def provider_capabilities():
    provider = provider_for('dry_run')
    capabilities = provider.capabilities
    providers = [{**capabilities.__dict__, 'enabled': True, 'output_kinds': ['video'],
                  'description': '本地分镜测试样片（非 AI 视频）', 'duration_range': [1, 8], 'resolutions': ['360P', '480P', '720P']}]
    providers.append({**MiniMaxVideoProvider().capabilities.__dict__, 'enabled': bool(credential()), 'output_kinds': ['video'], 'description': 'MiniMax H3 · 支持文生视频、首尾帧和多模态参考', 'duration_range': [4, 15], 'resolutions': ['768p', '2k'],
                      'aspect_ratios': ['16:9', '9:16', '21:9', '4:3', '1:1', '3:4'],
                      'modes': ['text-to-video', 'first-frame', 'first-last', 'reference'],
                      'defaults': {'duration_sec': 4, 'resolution': '768p', 'aspect_ratio': '16:9', 'mode': 'text-to-video'}})
    return {'providers': providers}


class QuoteInput(BaseModel):
    parameters: dict = Field(default_factory=dict)


@router.get('/providers/minimax/connection')
async def connection_state(request: Request):
    raise HTTPException(410, '此管理接口已停用')


@router.post('/providers/minimax/connection')
async def connection_save(request: Request):
    raise HTTPException(410, '此管理接口已停用')


@router.post('/projects/{project_id}/generation-quote')
async def generation_quote(project_id: str, request: Request, body: QuoteInput):
    require_local(request)
    with connect() as db:
        project = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
        if project is None:
            raise HTTPException(404, '项目不存在')
        if project['status'] != 'ready_for_generation':
            raise HTTPException(409, '请先完成当前项目人工审批')
    parameters = bind_parameters(project_id, {'aspect_ratio': project['aspect_ratio'], **body.parameters})
    try:
        parameters = prepare_references(project_id, parameters)
        price = await MiniMaxVideoProvider().estimate(parameters)
        return issue_quote(project_id, project['revision'], parameters, price)
    except ProviderError as error:
        raise HTTPException(400, str(error)) from error


@router.post('/projects/{project_id}/generation-tasks', status_code=201)
async def create_generation_task(project_id: str, body: GenerationTaskCreate, request: Request):
    if body.mode == 'real':
        require_local(request)
    task, created = await service.create(project_id, body)
    if not created:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=200, content=task)
    return task


@router.get('/projects/{project_id}/generation-tasks')
async def list_generation_tasks(project_id: str):
    return {'tasks': await service.list(project_id)}


@router.get('/projects/{project_id}/generation-orders/{quote_id}')
def generation_order_receipt(project_id: str, quote_id: str, request: Request):
    """Read the original accepted order even after quote expiry/restart/revision changes."""
    require_local(request)
    key = stable_key(project_id, 'video', None, 'real', {'quote_id': quote_id})
    with connect() as db:
        row = db.execute('SELECT * FROM generation_tasks WHERE project_id=? AND idempotency_key=?', (project_id, key)).fetchone()
        if row is None:
            raise HTTPException(404, '尚未找到原订单；此查询不会重新提交生成')
        return task_payload(row)


@router.get('/projects/{project_id}/generation-tasks/{task_id}')
async def read_generation_task(project_id: str, task_id: str):
    return await service.get(project_id, task_id)


@router.post('/projects/{project_id}/generation-tasks/{task_id}/retry')
async def retry_generation_task(project_id: str, task_id: str, request: Request):
    require_local(request)
    return await service.retry(project_id, task_id)


@router.post('/projects/{project_id}/generation-tasks/{task_id}/refresh')
async def refresh_generation_task(project_id: str, task_id: str, request: Request):
    require_local(request)
    return await service.refresh(project_id, task_id)


@router.post('/projects/{project_id}/generation-tasks/recover')
async def recover_generation_tasks(project_id: str, request: Request):
    require_local(request)
    return {'tasks': await service.recover(project_id, age_seconds=0)}
