from fastapi import APIRouter

from .domain import ApprovalCreate, ResumeRequest, RunCreate
from .service import WorkflowService

router = APIRouter()
service = WorkflowService()


@router.post('/projects/{project_id}/runs', status_code=201)
async def create_run(project_id: str, body: RunCreate):
    return await service.start(project_id, body)


@router.get('/projects/{project_id}/runs/{run_id}')
async def read_run(project_id: str, run_id: str):
    result = await service.get_run(run_id)
    if result.get('project_id') != project_id:
        from fastapi import HTTPException
        raise HTTPException(404, '工作流运行不存在')
    return result


@router.get('/projects/{project_id}/runs')
async def list_runs(project_id: str):
    from .repository import connect
    from fastapi import HTTPException
    with connect() as db:
        if not db.execute('SELECT 1 FROM projects WHERE id=?', (project_id,)).fetchone():
            raise HTTPException(404, '项目不存在')
        return {'runs': [service._payload(row) for row in db.execute(
            'SELECT * FROM workflow_runs WHERE project_id=? ORDER BY created_at DESC,rowid DESC', (project_id,))]}


@router.post('/projects/{project_id}/runs/{run_id}/resume')
async def resume_run(project_id: str, run_id: str, body: ResumeRequest = ResumeRequest()):
    result = await service.get_run(run_id)
    if result.get('project_id') != project_id:
        from fastapi import HTTPException
        raise HTTPException(404, '工作流运行不存在')
    return await service.resume(run_id)


@router.get('/projects/{project_id}/versions')
async def list_versions(project_id: str):
    return await service.versions(project_id)


@router.post('/projects/{project_id}/approvals')
async def create_approval(project_id: str, body: ApprovalCreate):
    current = await service.get_run(body.run_id)
    if current.get('project_id') != project_id:
        from fastapi import HTTPException
        raise HTTPException(404, '工作流运行不存在')
    result = await service.approve(body)
    return result


@router.get('/projects/{project_id}/characters')
async def list_characters(project_id: str):
    result = await service.designs(project_id)
    return {'characters': result['characters']}


@router.get('/projects/{project_id}/scenes')
async def list_scenes(project_id: str):
    result = await service.designs(project_id)
    return {'scenes': result['scenes']}
