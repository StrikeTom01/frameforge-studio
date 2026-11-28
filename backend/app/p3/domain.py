from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

MediaKind = Literal['image', 'video', 'audio']
TaskMode = Literal['dry_run', 'real']


class GenerationTaskCreate(BaseModel):
    kind: MediaKind
    mode: TaskMode = 'dry_run'
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=180)
    shot_version_id: str | None = Field(default=None, min_length=8, max_length=120)
    estimated_cost_usd: float = Field(default=0, ge=0, le=100000)
    parameters: dict = Field(default_factory=dict)
    max_attempts: int = Field(default=3, ge=1, le=5)
    quote_id: str | None = None
    confirm_paid: bool = False
    max_cost_rmb: float | None = Field(default=None, ge=0, le=10000, allow_inf_nan=False)
