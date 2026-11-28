from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

Purpose = Literal['idea', 'prompt', 'script', 'character', 'scene', 'storyboard']
PURPOSES = ['idea', 'prompt', 'script', 'character', 'scene', 'storyboard']


class DraftCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model_id: str = Field(min_length=1, max_length=128, pattern=r'^[a-zA-Z0-9._-]+$')
    purpose: Purpose
    input: str = Field(min_length=1, max_length=40000)
    instruction: str = Field(default='', max_length=4000)
    project_id: str | None = Field(default=None, min_length=1, max_length=120)
    request_id: str = Field(min_length=8, max_length=128, pattern=r'^[a-zA-Z0-9._-]+$')
    confirm_usage: bool = False

    @field_validator('input')
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError('请先输入创作要求或需要生成的内容')
        return value


class DraftApply(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=1)
    content: str | None = Field(default=None, min_length=1, max_length=40000)


class DocumentSave(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=1)
    content: str = Field(min_length=1, max_length=40000)


class ShotDraft(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default='', max_length=2000)
    prompt: str = Field(min_length=1, max_length=6000)
    camera: str = Field(default='固定机位', max_length=100)
    duration_sec: int = Field(default=4, ge=1, le=30)


class StoryboardDraft(BaseModel):
    model_config = ConfigDict(extra='forbid')
    shots: list[ShotDraft] = Field(min_length=1, max_length=40)


class QuickCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(default='单镜头创作', min_length=1, max_length=90)
    concept: str = Field(min_length=10, max_length=3000)
    aspect_ratio: Literal['16:9', '9:16', '1:1', '4:3'] = '16:9'
    visual_style: str = Field(default='按画面描述', max_length=80)
    duration_sec: int = Field(default=4, ge=4, le=15)
    confirm_content: bool = False
    request_id: str = Field(min_length=8, max_length=128, pattern=r'^[a-zA-Z0-9._-]+$')

    @field_validator('concept')
    @classmethod
    def meaningful(cls, value):
        if len(value.strip()) < 10:
            raise ValueError('画面描述至少十个字符')
        return value.strip()
