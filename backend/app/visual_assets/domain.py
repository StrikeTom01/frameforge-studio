from typing import Literal, Annotated
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator

Kind = Literal['character', 'scene', 'style']
Identifier = Annotated[str, Field(min_length=1, max_length=120)]

class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')

class EntityCreate(StrictModel):
    kind: Kind
    name: str = Field(min_length=1, max_length=120)

    @field_validator('name')
    @classmethod
    def nonblank(cls, value):
        if not value.strip(): raise ValueError('名称不能为空')
        return value.strip()

class VersionCreate(StrictModel):
    expected_version: int = Field(ge=0)
    description: str = Field(default='', max_length=12000)
    variant_key: str = Field(default='default', min_length=1, max_length=80, pattern=r'^[\w-]+$')
    slots: dict[str, Identifier] = Field(default_factory=dict, max_length=6)
    attributes: dict[Annotated[str, Field(max_length=80)], Annotated[str, Field(max_length=2000)]] = Field(default_factory=dict, max_length=20)
    style_version_id: Identifier | None = None

class VersionApproval(StrictModel):
    expected_digest: str = Field(pattern=r'^[0-9a-f]{64}$')
    confirm: bool = False
    request_id: UUID

class VisualRef(StrictModel):
    entity_id: Identifier
    version_id: Identifier
    view: str = Field(min_length=1,max_length=40)
    purpose: Literal['reference','first_frame','last_frame'] = 'reference'

class BindingSave(StrictModel):
    expected_revision: int = Field(ge=1)
    expected_binding_version: int = Field(ge=0)
    character_refs: list[VisualRef] = Field(default_factory=list, max_length=12)
    scene_ref: VisualRef | None = None
    style_ref: VisualRef | None = None
    request_id: UUID | None = None
