"""C12 definition endpoints. No saving or validation route submits execution."""
from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, Path

from . import definition_repository as repository
from .definition_domain import (
    DefinitionUpdate, LayoutUpdate, ValidationRequest, parse_request, registry, result,
)

router = APIRouter()


@router.get('/registry')
def get_registry(project_id: str):
    repository.check_project(project_id)
    return registry()


@router.get('/custom')
def get_custom(project_id: str):
    return repository.read(project_id)


@router.put('/custom/definition')
def put_definition(project_id: str, payload: dict[str, Any] = Body(...)):
    repository.check_project(project_id)
    body, errors = parse_request(DefinitionUpdate, payload)
    if errors: raise HTTPException(422, result(errors))
    return repository.save_definition(project_id, body)


@router.patch('/custom/layout')
def patch_layout(project_id: str, payload: dict[str, Any] = Body(...)):
    repository.check_project(project_id)
    body, errors = parse_request(LayoutUpdate, payload)
    if errors: raise HTTPException(422, result(errors))
    return repository.save_layout(project_id, body)


@router.post('/custom/validate')
def validate_custom(project_id: str, payload: dict[str, Any] = Body(...)):
    repository.check_project(project_id)
    body, errors = parse_request(ValidationRequest, payload)
    if errors: return result(errors)
    return repository.validate(project_id, body, targets=body.targets)


@router.get('/custom/definitions')
def get_definitions(project_id: str):
    return repository.list_definitions(project_id)


@router.get('/custom/definitions/{revision}')
def get_definition(project_id: str, revision: Annotated[int, Path(ge=1)]):
    return repository.read_definition(project_id, revision)
