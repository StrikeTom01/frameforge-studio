"""Replay sanitized live pricing evidence, with no DB writes or external requests."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path

import httpx
import pytest
from backend.app.image_generation.domain import CAPABILITY_REVISION
from backend.app.image_generation.provider import H3ImageProvider
from backend.app.p3.providers import ProviderError

EVIDENCE=Path(__file__).resolve().parents[2]/'docs/canvas-plan-20261121/evidence'


def evidence(name):
    return json.loads((EVIDENCE/name).read_text(encoding='utf-8'))


def input_for(mode):
    return dict(model_id='minimax-h3-image',capability_revision=CAPABILITY_REVISION,
        prompt='Synthetic geometric robot, front view, plain background.',resolution='1K',
        aspect_ratio='1:1',count=1,mode=mode,
        references=[] if mode=='text-to-image' else [
            {'purpose':'composition','source':{'type':'asset','asset_id':'offline-asset'}}])


@pytest.mark.parametrize('mode',['text-to-image','multi-reference'])
def test_estimate_uses_size_only_and_real_normalized_price_without_mutating_input(monkeypatch,mode):
    raw=evidence('image-live-pricing-safe.json')
    normalized=evidence('image-live-pricing-normalized-safe.json')
    calls=[];parameters=input_for(mode);original=deepcopy(parameters)
    def handler(request):
        assert request.method=='POST' and request.url.path=='/v1/pricing-estimate'
        body=json.loads(request.content);calls.append(body)
        # Faithfully reproduce the old observed rejection and new observed success.
        size_only=body['params'].get('size')=='1K' and 'resolution' not in body['params']
        return httpx.Response(200,json=normalized if size_only else raw)
    provider=H3ImageProvider();provider._key_override='isolated-price-fixture'
    monkeypatch.setattr(provider,'_client',lambda **kwargs:httpx.AsyncClient(transport=httpx.MockTransport(handler),**kwargs))
    price=asyncio.run(provider.estimate(parameters))
    assert parameters==original and len(calls)==1
    wire=calls[0]
    expected=dict(prompt=parameters['prompt'],size='1K',aspect_ratio='1:1',count=1,mode=mode)
    if mode=='multi-reference': expected['images']=['https://example.com/image.png']
    assert wire==dict(model='minimax-h3-image',modality='image',params=expected)
    assert price==dict(estimated_rmb=normalized['effective_total_rmb'],maximum_rmb=normalized['max_effective_total_rmb'],
        required_freeze_rmb=normalized['required_freeze_rmb'],billing_mode='token_metered',currency='CNY')
    # Mapping is endpoint-specific: the already verified invoke envelope is unchanged.
    invoke=provider.params(parameters,[] if mode=='text-to-image' else ['https://cdn.token6688.com/reference.png'])
    assert invoke['resolution']=='1K' and invoke['aspect_ratio']=='1:1' and 'size' not in invoke


@pytest.mark.parametrize('response_kind',['observed_alias_adjustments','changed_tier','changed_aspect'])
def test_pricing_adjustments_still_fail_closed(monkeypatch,response_kind):
    response=evidence('image-live-pricing-safe.json')
    if response_kind=='changed_tier':
        response['param_adjustments']=[dict(param='size',requested='1K',applied='2K',reason='unsupported_tier')]
    if response_kind=='changed_aspect':
        response['param_adjustments']=[dict(param='aspect_ratio',requested='1:1',applied='16:9',reason='unsupported_shape')]
    parameters=input_for('text-to-image');original=deepcopy(parameters);calls=[]
    def handler(request):
        assert request.url.path=='/v1/pricing-estimate'
        calls.append(request.url.path)
        return httpx.Response(200,json=response)
    provider=H3ImageProvider();provider._key_override='isolated-price-fixture'
    monkeypatch.setattr(provider,'_client',lambda **kwargs:httpx.AsyncClient(transport=httpx.MockTransport(handler),**kwargs))
    with pytest.raises(ProviderError) as exc:
        asyncio.run(provider.estimate(parameters))
    assert exc.value.code=='IMAGE_PARAMETER_ADJUSTMENT'
    assert parameters==original and len(calls)==1


def test_invoke_parameter_mapping_still_matches_safe_runtime_request():
    recorded=evidence('image-dry-run-fields.json')['request']
    parameters=input_for('text-to-image');parameters['prompt']=recorded['params']['prompt']
    assert H3ImageProvider.params(parameters)==recorded['params']
