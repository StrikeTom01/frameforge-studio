from typing import Literal, Annotated
from uuid import UUID
from pydantic import Field, model_validator
from ..visual_assets.domain import StrictModel, Identifier

MODEL_ID = 'minimax-h3-image'
CAPABILITY_REVISION = 'h3-image-generate-1k-square-v1'


class ImageTarget(StrictModel):
    entity_id: Identifier
    kind: Literal['character', 'scene', 'style']
    slot: str
    base_version_id: Identifier | None = None
    expected_entity_version: int = Field(ge=0, strict=True)
    variant_key: str | None = Field(default=None, min_length=1, max_length=80, pattern=r'^[\w-]+$')


class AssetSource(StrictModel):
    type: Literal['asset']
    asset_id: Identifier


class VersionSource(StrictModel):
    type: Literal['visual_version']
    entity_id: Identifier
    version_id: Identifier
    slot: str


class ImageReference(StrictModel):
    purpose: Literal['identity', 'scene', 'style', 'composition']
    source: Annotated[AssetSource | VersionSource, Field(discriminator='type')]


class ImageInput(StrictModel):
    model_id: Literal['minimax-h3-image']
    capability_revision: Literal['h3-image-generate-1k-square-v1']
    mode: Literal['text-to-image', 'multi-reference']
    prompt: str = Field(min_length=1, max_length=32000)
    resolution: Literal['1K']
    aspect_ratio: Literal['1:1']
    count: Annotated[int, Field(strict=True, ge=1, le=1)]
    references: list[ImageReference] = Field(default_factory=list, max_length=16)
    target: ImageTarget | None = None

    @model_validator(mode='after')
    def valid_mode(self):
        if not self.prompt.strip(): raise ValueError('提示词不能为空')
        if bool(self.references) != (self.mode == 'multi-reference'):
            raise ValueError('文生图无参考；多参考至少需要一张图片')
        return self


class QuoteRequest(StrictModel):
    expected_project_revision: int = Field(ge=1, strict=True)
    input: ImageInput


class ImageSubmit(StrictModel):
    request_id: UUID
    quote_id: Identifier
    expected_input_digest: str = Field(pattern=r'^[a-f0-9]{64}$')
    confirm_paid: bool = Field(strict=True)
    confirm_reference_transfer: bool = Field(default=False, strict=True)


class ImageAdopt(StrictModel):
    request_id: UUID
    output_id: Identifier
    target: ImageTarget


def catalog():
    from ..p3.ningke import credential
    enabled = bool(credential())
    model = dict(id=MODEL_ID, name='MiniMax H3 Image', enabled=enabled,
        unavailable_reason=None if enabled else '后端图片服务尚未配置', capability_revision=CAPABILITY_REVISION,
        taskKinds=['image_generate'], operation='generate', enabled_modes=['text-to-image','multi-reference'],
        documented_modes=['text-to-image','multi-reference','image-edit'],
        acceptedReferencePurposes=['identity','scene','style','composition'], maxReferences=16,
        resolutions=['1K'], aspectRatios=['1:1'],
        allowed_combinations=[dict(mode=m,resolution='1K',aspect_ratio='1:1',count=1) for m in ['text-to-image','multi-reference']],
        limits=dict(prompt_chars=32000,min_reference_edge=128,max_reference_edge=8192,max_reference_bytes=15*1024*1024,
                    max_reference_pixels=32000000,min_reference_aspect=.25,max_reference_aspect=4),
        supportsSeed=False,supportsStatus=True,supportsCancel=False,
        availability='available' if enabled else 'unconfigured',
        provenance=dict(verification='dry_run_validated',evidence_ids=['image-dry-run-fields.json','image-dry-run-normalized-safe.json']))
    return {'models':[model], 'default_model_id':MODEL_ID if enabled else None}
