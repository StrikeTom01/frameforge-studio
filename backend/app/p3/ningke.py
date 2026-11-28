"""Ningke gateway contract, verified against /openapi.json on 2026-11-20.

No official MiniMax endpoint assumptions: this adapter targets Ningke only.
"""
import hashlib
import ipaddress
import math
import os
import re
from pathlib import Path
import socket
import subprocess
from urllib.parse import quote, urlsplit

import httpx
import imageio_ffmpeg

def credential():
    value = os.environ.get('FRAMEFORGE_MINIMAX_API_KEY', '').strip()
    return value if value and not value.startswith('{{') and not any(c.isspace() for c in value) else ''


def safe_error(value):
    text = str(value.get('message', '远端生成失败') if isinstance(value, dict) else value or '远端生成失败')
    if credential():
        text = text.replace(credential(), '[REDACTED]')
    text = re.sub(r'https?://\S+|(?i:bearer)\s+\S+|sk-[\w-]+', '[REDACTED]', text)
    return text[:400]


def normalize(parameters):
    from .providers import ProviderError
    prompt = str(parameters.get('prompt', '')).strip()
    if not prompt or len(prompt) > 20000:
        raise ProviderError('提示词需要 1–20000 字符', code='INVALID_PROMPT')
    duration = parameters.get('duration_sec', 4)
    if isinstance(duration, bool) or str(duration) not in {str(i) for i in range(4, 16)}:
        raise ProviderError('H3 时长需要 4–15 秒整数', code='INVALID_DURATION')
    resolution = str(parameters.get('resolution', '768p')).lower()
    ratio = parameters.get('aspect_ratio', '16:9')
    if resolution not in {'768p', '2k'} or ratio not in {'16:9', '9:16', '21:9', '4:3', '1:1', '3:4'}:
        raise ProviderError('H3 分辨率或画幅无效', code='INVALID_PARAMETERS')
    mode = parameters.get('mode', 'text-to-video')
    if mode not in {'text-to-video', 'first-frame', 'first-last', 'reference'}:
        raise ProviderError('H3 生成模式无效', code='INVALID_MODE')
    params = dict(duration=str(duration), resolution=resolution, aspect_ratio=ratio, mode=mode)
    for name, maximum in [('images', 9), ('videos', 3), ('audios', 3)]:
        refs = parameters.get(name, [])
        if not isinstance(refs, list) or len(refs) > maximum:
            raise ProviderError('参考素材数量或格式无效', code='INVALID_REFERENCES')
        for ref in refs:
            if not isinstance(ref, str) or len(ref) > 4096 or not (ref.startswith('asset://') or (urlsplit(ref).scheme == 'https' and urlsplit(ref).hostname)):
                raise ProviderError('参考素材需要公网 HTTPS 地址', code='INVALID_REFERENCES')
        if refs:
            params[name] = refs
    if mode == 'text-to-video' and any(params.get(k) for k in ('images', 'videos', 'audios')):
        raise ProviderError('文生视频不接收参考素材，请切换模式', code='INVALID_REFERENCES')
    if mode in {'first-frame', 'first-last'} and (not params.get('images') or params.get('videos') or params.get('audios')):
        raise ProviderError('首帧/首尾帧需要图片，不能混入音视频参考', code='INVALID_REFERENCES')
    if mode == 'first-last':
        if len(params['images']) != 2:
            raise ProviderError('首尾帧模式请提供两张图片，依次为首帧和尾帧', code='INVALID_REFERENCES')
        params['end_image_url'] = params['images'][-1]
        params['images'] = params['images'][:1]
    if mode == 'reference' and not (params.get('images') or params.get('videos')):
        raise ProviderError('多模态参考至少需要图片或视频', code='INVALID_REFERENCES')
    if params.get('videos'):
        seconds = parameters.get('video_total_duration_sec', 0)
        if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or not 2 <= seconds <= 15:
            raise ProviderError('请填写参考视频合计时长（2–15 秒）', code='INVALID_REFERENCES')
        params['video_total_duration_sec'] = seconds
    return {'model': 'minimax-h3', 'prompt': prompt, 'params': params}


class NingkeVideoProvider:
    def _base_url(self):
        from .providers import ProviderError
        base = os.environ.get('FRAMEFORGE_MINIMAX_BASE_URL', 'https://ningke.token6688.com').rstrip('/')
        if base != 'https://ningke.token6688.com':
            raise ProviderError('此适配器只支持宁客网关，请使用 https://ningke.token6688.com', code='GATEWAY_MISMATCH')
        return base

    def _headers(self):
        from .providers import ProviderError
        key = getattr(self, '_key_override', None) or credential()
        if not key or key.startswith('{{'):
            raise ProviderError('视频服务暂不可用，请稍后再试', code='MINIMAX_CREDENTIAL_MISSING')
        return {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}

    async def _request(self, method, path, payload=None):
        from .providers import ProviderError
        try:
            async with httpx.AsyncClient(timeout=getattr(self, '_timeout_override', 60)) as client:
                response = await client.request(method, self._base_url() + path, headers=self._headers(), json=payload)
        except httpx.HTTPError as error:
            raise ProviderError('宁客网络连接中断；同单恢复使用原幂等标识，不新建订单', transient=True, code='NINGKE_NETWORK_ERROR') from None
        if response.status_code >= 400:
            raise ProviderError(f'视频服务暂时无法处理请求（{response.status_code}）', transient=response.status_code in {429, 500, 502, 503, 504}, code=f'NINGKE_HTTP_{response.status_code}')
        try:
            body = response.json()
        except ValueError as error:
            raise ProviderError('宁客响应不是 JSON', transient=True, code='NINGKE_INVALID_RESPONSE') from None
        if not isinstance(body, dict) or body.get('code', 200) not in (0, 200):
            raise ProviderError('宁客未接受请求，请查看平台调用记录', code='NINGKE_REQUEST_REJECTED')
        return body, response.headers.get('X-Request-Id')

    async def connection(self):
        body, _ = await self._request('GET', '/v1/skills/models/minimax-h3')
        data = body.get('data', body)
        if not isinstance(data, dict) or data.get('name') != 'minimax-h3':
            from .providers import ProviderError
            raise ProviderError('网关未返回 H3 模型详情', code='MODEL_UNAVAILABLE')
        return {'connected': True, 'model': 'minimax-h3', 'display_name': data.get('display_name', 'MiniMax H3')}

    async def estimate(self, parameters):
        from .providers import ProviderError
        payload = normalize(parameters)
        from .references import wire_references
        payload['params'] = wire_references(parameters, payload['params'], estimate=True)
        body, _ = await self._request('POST', '/v1/pricing-estimate', {'model': payload['model'], 'params': payload['params'], 'modality': 'video'})
        body = body.get('data', body)
        if not isinstance(body, dict):
            raise ProviderError('估价响应格式无效', code='INVALID_QUOTE')
        prices = [body.get(k) for k in ('effective_total_rmb', 'max_effective_total_rmb', 'required_freeze_rmb')]
        if any(isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or p < 0 for p in prices):
            raise ProviderError('网关没有返回完整人民币估价，禁止提交', code='INVALID_QUOTE')
        return {'estimated_rmb': prices[0], 'maximum_rmb': max(prices), 'currency': 'CNY'}

    async def submit(self, kind, parameters, idempotency_key, attempt):
        from .providers import ProviderError
        if kind != 'video':
            raise ProviderError('H3 接口只支持视频', code='MINIMAX_KIND_UNSUPPORTED')
        payload = normalize(parameters)
        from .references import wire_references
        payload['params'] = wire_references(parameters, payload['params'])
        payload['client_request_id'] = hashlib.sha256(idempotency_key.encode()).hexdigest()
        body, request_id = await self._request('POST', '/v1/media/generate', payload)
        data = body.get('data')
        task_id = data.get('task_id') if isinstance(data, dict) else None
        if not isinstance(task_id, str) or not task_id:
            raise ProviderError('提交回执缺少任务号，请使用原订单恢复', transient=True, code='NINGKE_INVALID_RESPONSE')
        return {'status': 'submitted', 'provider_job_id': task_id, 'request_id': request_id, 'message': '已提交宁客 MiniMax H3，等待真实视频结果'}

    async def status(self, provider_job_id):
        from .providers import ProviderError
        body, request_id = await self._request('GET', '/v1/tasks/' + quote(provider_job_id, safe=''))
        remote = body.get('status')
        result = {'status': 'running', 'provider_job_id': provider_job_id, 'request_id': request_id, 'message': '远端任务处理中'}
        if body.get('is_final') is not True:
            return result
        if remote == 'failed' or body.get('error'):
            result.update(status='failed', message='宁客视频生成失败：' + safe_error(body.get('error')), error_code='REMOTE_GENERATION_FAILED')
            return result
        if remote != 'completed' or not body.get('output_url'):
            raise ProviderError('远端终态缺少可验证视频结果', transient=True, code='NINGKE_RESULT_MISSING')
        artifact = await self._download(body['output_url'], provider_job_id)
        result.update(status='completed', result=artifact, message='真实视频已下载并校验')
        return result

    async def _download(self, url, provider_job_id):
        from .providers import ProviderError
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443):
            raise ProviderError('结果地址必须是公网 HTTPS', code='UNSAFE_ARTIFACT_URL')
        try:
            addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
            ips = {ipaddress.ip_address(item[4][0]) for item in addresses}
            proxy = os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy')
            # Clash fake-IP DNS uses the benchmarking range. Permit only this
            # gateway's exact CDN through an explicit HTTPS proxy CONNECT; the
            # proxy resolves the CDN itself and TLS still verifies its hostname.
            # Do not turn off SSRF checks for arbitrary hosts/private addresses,
            # and never let NO_PROXY silently bypass this required proxy path.
            proxy_cdn = bool(proxy and urlsplit(proxy).scheme in {'http', 'https'}
                             and parsed.hostname == 'cdn.token6688.com' and ips
                             and all(ip.version == 4 and ip in ipaddress.ip_network('198.18.0.0/15') for ip in ips))
            if not ips or (any(not ip.is_global for ip in ips) and not proxy_cdn):
                raise ProviderError('结果地址不是公网地址', code='UNSAFE_ARTIFACT_URL')
        except OSError as error:
            raise ProviderError('视频地址暂时无法解析', transient=True, code='DOWNLOAD_DNS_ERROR') from None
        directory = Path(os.environ.get('FRAMEFORGE_DATA', str(Path(__file__).resolve().parents[3] / 'data'))) / 'media' / 'generated'
        directory.mkdir(parents=True, exist_ok=True)
        filename = 'minimax-' + hashlib.sha256(provider_job_id.encode()).hexdigest()[:32] + '.mp4'
        output = directory / filename
        temporary = output.with_suffix('.part')
        try:
            proxy_options = {'proxy': proxy, 'trust_env': False} if proxy_cdn else {}
            async with httpx.AsyncClient(timeout=120, follow_redirects=False, **proxy_options) as client:
                async with client.stream('GET', url) as response:
                    if response.status_code != 200:
                        raise ProviderError('视频下载未返回文件，可恢复查询', transient=True, code='DOWNLOAD_FAILED')
                    total = 0
                    with temporary.open('wb') as stream:
                        async for chunk in response.aiter_bytes():
                            total += len(chunk)
                            if total > 512 * 1024 * 1024:
                                raise ProviderError('视频超过 512MB 下载上限', code='ARTIFACT_TOO_LARGE')
                            stream.write(chunk)
            checked = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-protocol_whitelist', 'file,pipe', '-i', str(temporary), '-map', '0:v:0', '-frames:v', '1', '-f', 'null', '-'], capture_output=True, timeout=45)
            if checked.returncode or temporary.stat().st_size < 32:
                raise ProviderError('返回文件无法解码为视频，未标记成功', transient=True, code='INVALID_VIDEO')
            temporary.replace(output)
        except (httpx.HTTPError, OSError, subprocess.TimeoutExpired) as error:
            raise ProviderError('视频下载或校验失败，可恢复原任务', transient=True, code='DOWNLOAD_FAILED') from None
        finally:
            temporary.unlink(missing_ok=True)
        return {'artifact_url': f'/media/generated/{filename}', 'artifact_filename': filename, 'media_type': 'video/mp4', 'label': 'MINIMAX H3 · 宁客真实生成'}

    async def cancel(self, provider_job_id):
        from .providers import ProviderError
        raise ProviderError('宁客文档未提供取消生成接口', code='CANCEL_UNSUPPORTED')
