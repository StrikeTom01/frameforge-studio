from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from ..p3.connection import require_local
from . import application


def local_access(request: Request):
    require_local(request)


router=APIRouter(dependencies=[Depends(local_access)])

class AdoptionCreate(BaseModel):
    task_id: str = Field(min_length=1)
    asset_id: str = Field(min_length=1)
    expected_revision: int = Field(ge=1)
    expected_shot_version_id: str = Field(min_length=1)
    expected_adoption_id: str | None

@router.get('/projects/{project_id}/production')
@router.get('/projects/{project_id}/production/adoptions')
def production(project_id: str):
    return application.read_project(project_id)

@router.post('/projects/{project_id}/shots/{shot_id}/adoptions')
def adoption(project_id: str,shot_id: str,body: AdoptionCreate):
    return application.adopt(project_id,shot_id,body)
