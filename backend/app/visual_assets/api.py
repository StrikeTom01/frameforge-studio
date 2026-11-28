from fastapi import APIRouter, Depends, HTTPException, Request
from ..p3.connection import require_local
from . import application as service
from .domain import EntityCreate, VersionCreate, VersionApproval, BindingSave


def local_access(request: Request):
    require_local(request)


router = APIRouter(dependencies=[Depends(local_access)])


@router.get('/projects/{project_id}/visual-assets')
def catalog(project_id: str):
    result = service.catalog(project_id)
    from ..image_generation.domain import catalog as image_catalog
    model = image_catalog()['models'][0]
    result['capabilities'] = {'image_generation': {
        'enabled': model['enabled'], 'reason': model['unavailable_reason'],
        'model_id': model['id'], 'verification': model['provenance']['verification']}}
    return result


@router.post('/projects/{project_id}/visual-assets/entities', status_code=201)
def entity(project_id: str, body: EntityCreate):
    return service.create_entity(project_id, body)


@router.post('/projects/{project_id}/visual-assets/entities/{entity_id}/versions', status_code=201)
def version(project_id: str, entity_id: str, body: VersionCreate):
    return service.create_version(project_id, entity_id, body)


@router.post('/projects/{project_id}/visual-assets/versions/{version_id}/approve')
def approve(project_id: str, version_id: str, body: VersionApproval):
    return service.approve_version(project_id, version_id, body)


@router.get('/projects/{project_id}/shots/{shot_id}/visual-bindings')
def read_binding(project_id: str, shot_id: str):
    return service.get_binding(project_id, shot_id)


@router.put('/projects/{project_id}/shots/{shot_id}/visual-bindings')
def save_binding(project_id: str, shot_id: str, body: BindingSave):
    return service.save_bindings(project_id, shot_id, body)


@router.get('/projects/{project_id}/shots/{shot_id}/visual-bindings/resolved')
def resolved_binding(project_id: str, shot_id: str, expected_digest: str | None = None):
    return service.resolve_shot_bindings(project_id, shot_id, expected_digest)


# Image routes inherit the same local access dependency and share the P3 engine.
from ..image_generation.api import router as image_router
router.include_router(image_router)
