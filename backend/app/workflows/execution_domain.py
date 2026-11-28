"""Closed C13 command contracts, stable digests and response primitives."""
import hashlib
import json
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, field_validator

from .definition_domain import Identifier, StrictModel

CommandId = Annotated[str, Field(pattern=r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')]
Digest = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
COMPILER_VERSION = 'dag-v1'


def timestamp():
    # Fast local nodes may complete within one second; clients refresh details on this value.
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def digest(value): return hashlib.sha256(canonical(value).encode()).hexdigest()


def fail(status, code, message, errors=None):
    raise HTTPException(status, {'code':code,'message':message,'errors':errors or []})


class VideoOptions(StrictModel):
    resolution: str | None = Field(default=None, max_length=16)


class CompileRequest(StrictModel):
    definition_revision: int = Field(ge=1)
    targets: list[Identifier] | None = Field(default=None, max_length=100)
    mode: Literal['real','dry_run']
    video_options: dict[Identifier, VideoOptions] = Field(default_factory=dict, max_length=100)

    @field_validator('targets')
    @classmethod
    def unique_targets(cls, value):
        if value is not None and len(set(value))!=len(value): raise ValueError('目标重复')
        return value


class StartRequest(CompileRequest):
    command_id: CommandId
    expected_input_digest: Digest


class RerunRequest(StartRequest):
    rerun_nodes: list[Identifier] = Field(min_length=1,max_length=100)


class CommandRequest(StrictModel):
    command_id: CommandId


class VideoAuthorization(StrictModel):
    quote_id: str = Field(min_length=1,max_length=200)
    confirm_paid: Literal[True]
    max_cost_rmb: float | None = Field(default=None,ge=0)


class ResumeRequest(CommandRequest):
    video_authorizations: dict[Identifier,VideoAuthorization] = Field(default_factory=dict,max_length=100)


def port_value(data_type, value):
    return {'type':data_type,'digest':digest(value),'value':value}


def empty_node(node):
    return dict(node_id=node['id'],type=node['type'],status='queued',input_digest=None,
                outputs={},task_id=None,reason_code=None,message=None,reused_from=None,
                inputs={},quote_parameters=None,review_action=None)
