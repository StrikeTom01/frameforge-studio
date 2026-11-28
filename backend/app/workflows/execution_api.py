"""Project-scoped C13/C14 HTTP boundary. All GET routes are read-only."""
import asyncio
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Body, Query, Request
from fastapi.responses import JSONResponse

from .compiler import compile_definition
from .definition_domain import parse_request
from .execution_domain import CompileRequest, StartRequest, RerunRequest, CommandRequest, ResumeRequest, fail
from . import execution_repository as repo
from .runner import advance, monitor


@asynccontextmanager
async def lifespan(app):
    task=asyncio.create_task(monitor())
    try: yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError): await task


router=APIRouter(prefix='/custom',lifespan=lifespan)


def parse(model,payload):
    body,errors=parse_request(model,payload)
    if errors: fail(422,'INVALID_REQUEST','请求格式无效',errors)
    return body


@router.post('/compile')
def compile_custom(project_id:str,payload:dict[str,Any]=Body(...)):
    return compile_definition(project_id,parse(CompileRequest,payload))


@router.post('/runs')
def create_run(project_id:str,background:BackgroundTasks,payload:dict[str,Any]=Body(...)):
    body=parse(StartRequest,payload)
    response,created=repo.create_run(project_id,body)
    if created: background.add_task(advance,project_id,response['id'])
    return JSONResponse(response,status_code=202 if created else 200)


@router.get('/requests/{command_id}')
def get_request(project_id:str,command_id:str):return repo.by_command(project_id,command_id)


@router.get('/runs')
def list_runs(project_id:str,cursor:str|None=None,limit:int=Query(default=20,ge=1,le=100)):
    return repo.list_runs(project_id,cursor,limit)


@router.get('/runs/{run_id}')
def get_run(project_id:str,run_id:str):return repo.get_run(project_id,run_id)


@router.get('/runs/{run_id}/snapshot')
def get_snapshot(project_id:str,run_id:str):return repo.get_snapshot(project_id,run_id)


@router.get('/runs/{run_id}/nodes/{node_id}')
def get_node(project_id:str,run_id:str,node_id:str):return repo.get_node(project_id,run_id,node_id)


@router.post('/runs/{run_id}/pause')
def pause_run(project_id:str,run_id:str,payload:dict[str,Any]=Body(...)):
    response,created=repo.control(project_id,run_id,parse(CommandRequest,payload),'pause')
    return JSONResponse(response,status_code=202 if created else 200)


@router.post('/runs/{run_id}/resume')
def resume_run(project_id:str,run_id:str,request:Request,background:BackgroundTasks,payload:dict[str,Any]=Body(...)):
    body=parse(ResumeRequest,payload)
    if body.video_authorizations:
        from ..p3.connection import require_local
        require_local(request)
    response,created=repo.control(project_id,run_id,body,'resume')
    if created: background.add_task(advance,project_id,run_id)
    return JSONResponse(response,status_code=202 if created else 200)


@router.post('/runs/{run_id}/rerun')
def rerun(project_id:str,run_id:str,background:BackgroundTasks,payload:dict[str,Any]=Body(...)):
    response,created=repo.create_run(project_id,parse(RerunRequest,payload),parent=run_id)
    if created: background.add_task(advance,project_id,response['id'])
    return JSONResponse(response,status_code=202 if created else 200)


@router.get('/runs/{run_id}/compare/{other_id}')
def compare(project_id:str,run_id:str,other_id:str):return repo.compare(project_id,run_id,other_id)
