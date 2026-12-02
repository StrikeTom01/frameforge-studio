from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Clip(Strict):
    asset_id: str | None = Field(default=None, min_length=1, max_length=100)
    task_id: str | None = Field(default=None, min_length=1, max_length=100)
    in_sec: float = Field(default=0, ge=0)
    out_sec: float = Field(gt=0)
    volume: float = Field(default=1, ge=0, le=2)

    @model_validator(mode='after')
    def valid(self):
        if bool(self.asset_id) == bool(self.task_id):
            raise ValueError('必须且只能选择一个本地素材或已完成视频任务')
        if self.out_sec - self.in_sec < 1 / 30:
            raise ValueError('片段至少需要一帧，且出点必须晚于入点')
        return self


class Music(Strict):
    asset_id: str = Field(min_length=1, max_length=100)
    volume: float = Field(default=0.25, ge=0, le=2)


class Timeline(Strict):
    expected_version: int = Field(ge=0)
    clips: list[Clip] = Field(min_length=1, max_length=100)
    music: Music | None = None
    aspect_ratio: Literal['16:9', '9:16', '1:1'] = '16:9'

    @model_validator(mode='after')
    def bounded(self):
        if sum(c.out_sec - c.in_sec for c in self.clips) > 1800:
            raise ValueError('基础导出总时长不能超过30分钟')
        return self


class ExportRequest(Strict):
    version: int = Field(ge=1)
    request_id: str = Field(min_length=1, max_length=100)


class AdoptionTimeline(Strict):
    expected_version: int = Field(ge=0)
    aspect_ratio: Literal['16:9', '9:16', '1:1'] = '16:9'


class RetryRequest(Strict):
    expected_attempt: int = Field(ge=1)
