"""Only gateway-advertised, supported chat models can be selected by clients."""
import asyncio
import re
import time
from fastapi import HTTPException
from ..p3.ningke import NingkeVideoProvider, credential
from ..p3.connection import credential_id
from ..p3.providers import ProviderError
from .domain import PURPOSES

_cache: dict = {}
_lock = asyncio.Lock()
LOCAL = {'id': 'local-mock', 'name': '离线规则草稿（Mock，非 AI）', 'enabled': True,
         'external': False, 'purposes': PURPOSES, 'billing': '不计费，固定规则示例'}


async def models(refresh=False):
    if not credential():
        return {'models': [LOCAL], 'default_model_id': LOCAL['id'], 'catalog_error': '文字模型暂不可用，可选择明确标记的离线示例'}
    fingerprint = credential_id()
    if not refresh and _cache.get('credential') == fingerprint and _cache.get('expires', 0) > time.monotonic():
        return _cache['result']
    async with _lock:
        if not refresh and _cache.get('credential') == fingerprint and _cache.get('expires', 0) > time.monotonic():
            return _cache['result']
        try:
            response, _ = await NingkeVideoProvider()._request('GET', '/v1/skills/models?type=chat')
            raw = response.get('models')
            if not isinstance(raw, list):
                raise ProviderError('模型目录响应无效', code='INVALID_MODEL_CATALOG')
            available = []
            seen = set()
            for model in raw:
                if not isinstance(model, dict) or model.get('type') != 'chat' or model.get('api_format') != 'openai' or model.get('api_endpoint') != '/v1/chat/completions':
                    continue
                name = model.get('name')
                if not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9._-]{1,128}', name) or name in seen or name == LOCAL['id']:
                    continue
                seen.add(name)
                available.append({'id': name, 'name': str(model.get('display_name') or name)[:160],
                                  'enabled': True, 'external': True, 'purposes': PURPOSES,
                                  'billing': '按所选模型的实际输入/输出 tokens 计费'})
            preferred = next((name for name in ('minimax-m3', 'deepseek-v4.1-flash', 'gpt-6-luna') if name in seen), None)
            available.sort(key=lambda item: (item['id'] != preferred, item['name']))
            result = {'models': available + [LOCAL], 'default_model_id': preferred or (available[0]['id'] if available else LOCAL['id'])}
            if not available:
                result['catalog_error'] = '网关暂无可用的兼容文本模型'
            _cache.update(credential=fingerprint, expires=time.monotonic() + 300, result=result)
            return result
        except ProviderError:
            # Do not offer stale models as verified after a refresh failure.
            _cache.clear()
            return {'models': [LOCAL], 'default_model_id': LOCAL['id'], 'catalog_error': '暂时无法读取文字模型目录，请稍后刷新；未自动调用离线模型'}


async def select_model(model_id):
    if model_id == LOCAL['id']:
        return LOCAL
    result = await models()
    model = next((m for m in result['models'] if m['id'] == model_id and m['enabled']), None)
    if not model:
        raise HTTPException(409, '所选模型当前不可用，请刷新模型列表后选择')
    return model
