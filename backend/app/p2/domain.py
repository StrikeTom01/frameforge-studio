from __future__ import annotations

from typing import Literal, TypedDict

from pydantic import BaseModel, Field

SourceMode = Literal['human', 'mock', 'llm']
RunMode = Literal['mock', 'llm']
ApprovalDecision = Literal['approved', 'rejected']


class RunCreate(BaseModel):
    mode: RunMode = 'mock'
    run_id: str | None = Field(default=None, min_length=8, max_length=120)


class ApprovalCreate(BaseModel):
    run_id: str = Field(min_length=8, max_length=120)
    target_type: str = Field(min_length=2, max_length=40)
    target_version_id: str = Field(min_length=8, max_length=120)
    decision: ApprovalDecision
    reason: str = Field(default='', max_length=2000)


class ResumeRequest(BaseModel):
    force: bool = False


class StudioGraphState(TypedDict, total=False):
    generation_epoch: int
    project_id: str
    run_id: str
    project_revision: int
    brief: dict
    script_version_id: str
    character_version_ids: list[str]
    scene_version_ids: list[str]
    design_version_id: str
    shot_version_ids: list[str]
    pending_approval: dict | None
    current_node: str
    completed_nodes: list[str]
    errors: list[dict]
    provider_mode: SourceMode
    script_result: dict
    script_text: str
    design_result: dict
    storyboard_result: dict
