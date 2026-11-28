from fastapi import APIRouter
from .domain import LayoutUpdate
from .repository import read, save_layout
from .definition_api import router as definition_router
from .execution_api import router as execution_router

router=APIRouter(prefix='/projects/{project_id}/canvases',tags=['canvas'])
router.include_router(definition_router)
router.include_router(execution_router)

@router.get('/default')
def get_default(project_id:str):return read(project_id)

@router.patch('/default/layout')
def update_layout(project_id:str,body:LayoutUpdate):return save_layout(project_id,body)
