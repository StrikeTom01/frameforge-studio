from fastapi import APIRouter, HTTPException, Request
from ..p3.connection import require_local
from . import catalog, service
from .domain import DraftCreate, DraftApply, Purpose, QuickCreate, DocumentSave

router = APIRouter()


@router.get('/quick-projects/requests/{request_id}')
def quick_project_receipt(request_id: str, request: Request):
    require_local(request)
    from ..main import database, detailed
    with database() as db:
        row = db.execute('SELECT project_id FROM quick_project_requests WHERE request_id=?', (request_id,)).fetchone()
        if row is None:
            raise HTTPException(404, '尚未找到该创作请求')
        return detailed(db, row['project_id'])


@router.post('/quick-projects', status_code=201)
async def quick_project(body: QuickCreate, request: Request):
    require_local(request)
    pid = service.quick_project(body)
    from ..main import database, detailed
    with database() as db:
        return detailed(db, pid)


@router.get('/assist/models')
async def assistant_models(request: Request, refresh: bool = False):
    require_local(request)
    return await catalog.models(refresh)


@router.post('/assist/drafts')
async def create_draft(body: DraftCreate, request: Request):
    require_local(request)
    return await service.create_draft(body)


@router.get('/assist/drafts')
async def list_drafts(request: Request, project_id: str | None = None, purpose: Purpose | None = None):
    require_local(request)
    return {'drafts': service.list_drafts(project_id, purpose)}


@router.get('/assist/drafts/{draft_id}')
async def read_draft(draft_id: str, request: Request):
    require_local(request)
    return service.get_draft(draft_id)


@router.get('/assist/requests/{request_id}')
async def read_request(request_id: str, request: Request):
    require_local(request)
    return service.get_request(request_id)


@router.post('/assist/drafts/{draft_id}/apply')
async def apply_draft(draft_id: str, body: DraftApply, request: Request):
    require_local(request)
    pid = service.apply_draft(draft_id, body)
    from ..main import database, detailed
    with database() as db:
        return detailed(db, pid)


@router.get('/projects/{project_id}/creative-documents')
async def creative_documents(project_id: str, request: Request):
    require_local(request)
    return {'documents': service.documents(project_id)}


@router.put('/projects/{project_id}/creative-documents/{purpose}')
async def save_document(project_id: str, purpose: str, body: DocumentSave, request: Request):
    require_local(request)
    pid = service.save_document(project_id, purpose, body)
    from ..main import database, detailed
    with database() as db:
        return detailed(db, pid)
