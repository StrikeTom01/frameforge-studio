from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Protocol

import httpx


class StructuredProvider(Protocol):
    mode: str

    async def generate_script(self, brief: dict[str, Any]) -> dict[str, Any]: ...
    async def generate_design(self, brief: dict[str, Any], script: str) -> dict[str, Any]: ...
    async def generate_storyboard(self, brief: dict[str, Any], script: str, design: dict[str, Any]) -> dict[str, Any]: ...


@dataclass
class MockProvider:
    mode: str = 'mock'

    async def generate_script(self, brief: dict[str, Any]) -> dict[str, Any]:
        title = brief['title']
        concept = brief['concept']
        return {'title': title, 'content': f'《{title}》\n\n故事创意：{concept}\n\n第一幕：主人公在熟悉的环境中发现异常。\n第二幕：一次选择让冲突升级，人物关系发生变化。\n第三幕：主人公完成选择，并留下一个可视化的情绪余韵。\n\n来源：Mock Provider（离线可复现），需要人工审核后才能进入下一阶段。'}

    async def generate_design(self, brief: dict[str, Any], script: str) -> dict[str, Any]:
        return {'characters': [{'name': '主人公', 'traits': '有明确目标、细腻、愿意改变', 'visual_anchor': brief['visual_style']}], 'scenes': [{'name': '主要场景', 'environment': '服务于故事主题的连续空间', 'lighting': '与情绪转折同步变化'}]}

    async def generate_storyboard(self, brief: dict[str, Any], script: str, design: dict[str, Any]) -> dict[str, Any]:
        return {'shots': [
            {'title': '建立世界', 'description': '用环境和光线介绍故事发生的地点与气氛', 'camera': '缓慢推近', 'duration_sec': 5, 'prompt': f"{brief['visual_style']}，建立镜头，保持角色和场景锚点一致"},
            {'title': '人物行动', 'description': '主人公做出第一个关键动作，明确目标', 'camera': '中景跟拍', 'duration_sec': 5, 'prompt': '角色中景，连续动作，情绪清晰，保持视觉一致性'},
            {'title': '冲突转折', 'description': '细节触发变化，节奏加快', 'camera': '特写切换', 'duration_sec': 6, 'prompt': '关键道具特写，光影变化，情绪转折'},
            {'title': '留下余韵', 'description': '以象征性的画面完成收束', 'camera': '缓慢拉远', 'duration_sec': 5, 'prompt': '收束镜头，主题意象，留白，电影感'},
        ]}


@dataclass
class OpenAICompatibleProvider:
    base_url: str
    api_key: str
    model: str
    mode: str = 'llm'

    async def _complete(self, system: str, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=self.base_url.rstrip('/'), timeout=60) as client:
            response = await client.post('/chat/completions', headers={'Authorization': f'Bearer {self.api_key}'}, json={'model': self.model, 'temperature': 0.2, 'response_format': {'type': 'json_object'}, 'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]})
            response.raise_for_status()
            content = response.json()['choices'][0]['message']['content']
            return json.loads(content)

    async def generate_script(self, brief: dict[str, Any]) -> dict[str, Any]:
        return await self._complete('输出 JSON：{"title": string, "content": string}。只输出合法 JSON。', brief)

    async def generate_design(self, brief: dict[str, Any], script: str) -> dict[str, Any]:
        return await self._complete('输出 JSON：{"characters": [{"name": string, "traits": string, "visual_anchor": string}], "scenes": [{"name": string, "environment": string, "lighting": string}]}。只输出合法 JSON。', {'brief': brief, 'script': script})

    async def generate_storyboard(self, brief: dict[str, Any], script: str, design: dict[str, Any]) -> dict[str, Any]:
        return await self._complete('输出 JSON：{"shots": [{"title": string, "description": string, "camera": string, "duration_sec": integer, "prompt": string}]}。只输出合法 JSON。', {'brief': brief, 'script': script, 'design': design})


def provider_for(mode: str) -> StructuredProvider:
    if mode == 'mock':
        return MockProvider()
    base_url = os.environ.get('FRAMEFORGE_LLM_BASE_URL', '').strip()
    api_key = os.environ.get('FRAMEFORGE_LLM_API_KEY', '').strip()
    model = os.environ.get('FRAMEFORGE_LLM_MODEL', '').strip()
    if not base_url or not api_key or not model:
        raise ValueError('llm 模式需要 FRAMEFORGE_LLM_BASE_URL、FRAMEFORGE_LLM_MODEL 和 FRAMEFORGE_LLM_API_KEY')
    return OpenAICompatibleProvider(base_url, api_key, model)
