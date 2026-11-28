from uuid import UUID
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from .domain import QuoteRequest, ImageSubmit, ImageAdopt, catalog
from . import application

router=APIRouter()

@router.get('/providers/image-models')
def image_models(): return catalog()

@router.post('/projects/{project_id}/visual-assets/image-quotes')
async def image_quote(project_id: str, body: QuoteRequest): return await application.quote(project_id,body)

@router.post('/projects/{project_id}/visual-assets/image-tasks')
async def image_submit(project_id: str, body: ImageSubmit):
    task,created=await application.submit(project_id,body)
    return JSONResponse(status_code=201 if created else 200,content=task)

@router.get('/projects/{project_id}/visual-assets/image-requests/{request_id}')
def image_request(project_id: str, request_id: UUID): return application.by_request(project_id,request_id)

@router.post('/projects/{project_id}/visual-assets/image-tasks/{task_id}/adopt')
def image_adopt(project_id: str, task_id: str, body: ImageAdopt): return application.adopt(project_id,task_id,body)
