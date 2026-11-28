from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Protocol

import httpx
from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, transient: bool = False, code: str = 'PROVIDER_ERROR'):
        super().__init__(message)
        self.transient = transient
        self.code = code


@dataclass(frozen=True)
class ProviderCapabilities:
    name: str
    media_kinds: tuple[str, ...]
    supports_status: bool
    supports_cancel: bool
    external: bool
    pricing_mode: str


class MediaProvider(Protocol):
    name: str

    async def submit(self, kind: str, parameters: dict[str, Any], idempotency_key: str, attempt: int) -> dict[str, Any]: ...
    async def status(self, provider_job_id: str) -> dict[str, Any]: ...
    async def cancel(self, provider_job_id: str) -> None: ...


@dataclass
class DryRunMediaProvider:
    name: str = 'mock-dry-run'
    capabilities: ProviderCapabilities = ProviderCapabilities(
        name='mock-dry-run', media_kinds=('image', 'video', 'audio'),
        supports_status=False, supports_cancel=False, external=False, pricing_mode='none',
    )

    async def submit(self, kind: str, parameters: dict[str, Any], idempotency_key: str, attempt: int) -> dict[str, Any]:
        if parameters.get('fail_once') and attempt == 1:
            raise ProviderError('本地 dry_run 注入的一次性可恢复失败', transient=True, code='SIMULATED_TRANSIENT_FAILURE')
        if parameters.get('always_fail'):
            raise ProviderError('本地 dry_run 注入的永久失败', transient=False, code='SIMULATED_PERMANENT_FAILURE')
        result: dict[str, Any] = {}
        if kind == 'video':
            result = _make_mock_video(parameters, idempotency_key)
        return {
            'status': 'dry_run',
            'provider_job_id': None,
            'request_id': None,
            'result': result,
            'message': (f'本地 Mock 已生成可播放视频工件，未提交外部 Provider。' if result
                        else f'仅完成 {kind} 任务规划，未提交外部 Provider。'),
        }

    async def status(self, provider_job_id: str) -> dict[str, Any]:
        return {'status': 'unknown', 'provider_job_id': provider_job_id, 'message': 'dry_run 没有外部任务 ID'}

    async def cancel(self, provider_job_id: str) -> None:
        return None


from .ningke import NingkeVideoProvider


@dataclass
class MiniMaxVideoProvider(NingkeVideoProvider):
    name: str = 'minimax-h3'
    capabilities: ProviderCapabilities = ProviderCapabilities(
        name='minimax-h3', media_kinds=('video',), supports_status=True,
        supports_cancel=False, external=True, pricing_mode='CNY',
    )


def provider_for(mode: str, kind: str = "video", model_id: str | None = None) -> MediaProvider:
    if mode == 'dry_run':
        return DryRunMediaProvider()
    if mode == 'real':
        if kind == 'image':
            from ..image_generation.provider import H3ImageProvider
            if model_id != 'minimax-h3-image':
                raise ValueError('原图片模型不可用，不能切换模型恢复任务')
            return H3ImageProvider()
        return MiniMaxVideoProvider()
    raise ValueError('当前版本未启用真实图像/视频/音频 Provider；请先完成供应商适配和凭据配置')


def _font(size: int):
    for candidate in ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/seguisym.ttf'):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def _duration(parameters: dict[str, Any]) -> float:
    raw = parameters.get('duration_sec', parameters.get('duration', 3))
    if isinstance(raw, str):
        match = re.search(r'\d+(?:\.\d+)?', raw)
        raw = float(match.group(0)) if match else 3
    return max(1.0, min(float(raw), 8.0))


def _size(parameters: dict[str, Any]) -> tuple[int, int]:
    ratio = str(parameters.get('aspect_ratio', parameters.get('ratio', '16:9')))
    short = {'360P': 360, '480P': 480, '720P': 720}.get(parameters.get('resolution'), 360)
    long = round(short * 16 / 9 / 2) * 2
    if '9:16' in ratio:
        return short, long
    if '1:1' in ratio:
        return short, short
    if '4:3' in ratio:
        return round(short * 4 / 3 / 2) * 2, short
    return long, short


def _make_mock_video(parameters: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
    """Create a deterministic local MP4 so the full task and playback path is testable."""
    data_dir = Path(os.environ.get('FRAMEFORGE_DATA', str(Path(__file__).resolve().parents[3] / 'data')))
    output_dir = data_dir / 'media' / 'generated'
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f'mock-video-{idempotency_key[:16]}.mp4'
    output = output_dir / filename
    width, height = _size(parameters)
    raw_shots = parameters.get('shots')
    shots = raw_shots if isinstance(raw_shots, list) and raw_shots else [{'title': 'FrameForge local video test', 'prompt': parameters.get('prompt', ''), 'duration_sec': parameters.get('duration_sec', 3)}]
    duration = _duration(parameters)
    shot_weights = [max(0.1, float(shot.get('duration_sec', 3) or 3)) for shot in shots]
    total_weight = sum(shot_weights)
    fps = 12
    frames = max(1, int(duration * fps))
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [ffmpeg, '-y', '-loglevel', 'error', '-f', 'rawvideo', '-vcodec', 'rawvideo',
               '-s', f'{width}x{height}', '-pix_fmt', 'rgb24', '-r', str(fps), '-i', '-',
               '-an', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(output)]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    base = Image.new('RGB', (1, height))
    for y in range(height):
        shade = int(22 * (1 - abs(y / height - 0.45)))
        base.putpixel((0, y), (10 + shade // 4, 17 + shade // 3, 38 + shade))
    base = base.resize((width, height))
    title_font = _font(max(20, width // 22))
    body_font = _font(max(12, width // 42))
    try:
        for index in range(frames):
            progress = index / max(frames - 1, 1)
            elapsed = progress * duration
            cursor = 0.0
            shot_index = 0
            for candidate_index, shot in enumerate(shots):
                shot_duration = duration * shot_weights[candidate_index] / total_weight
                if elapsed <= cursor + shot_duration or candidate_index == len(shots) - 1:
                    shot_index = candidate_index
                    break
                cursor += shot_duration
            shot = shots[shot_index]
            shot_title = str(shot.get('title', f'SHOT {shot_index + 1}')).strip()[:64]
            prompt = str(shot.get('prompt') or shot.get('description') or parameters.get('prompt', '')).strip()[:90]
            image = base.copy()
            draw = ImageDraw.Draw(image)
            draw.text((width * 0.08, height * 0.18), 'FRAMEFORGE', fill=(214, 195, 255), font=title_font)
            draw.text((width * 0.08, height * 0.38), f'SHOT {shot_index + 1:02d}  {shot_title}', fill=(191, 255, 147), font=title_font)
            draw.text((width * 0.08, height * 0.62), prompt, fill=(235, 238, 250), font=body_font)
            draw.text((width * 0.08, height * 0.78), 'LOCAL ONLY · NO PAID MODEL CALL', fill=(156, 170, 202), font=body_font)
            draw.rectangle((width * 0.08, height * 0.9, width * (0.08 + 0.84 * progress), height * 0.915), fill=(181, 255, 130))
            if index == 0:
                image.save(output.with_suffix('.jpg'), quality=90)
            assert process.stdin is not None
            process.stdin.write(image.tobytes())
        assert process.stdin is not None
        process.stdin.close()
        process.stdin = None
        stderr = process.stderr.read() if process.stderr else b''
        code = process.wait()
        if code != 0:
            raise ProviderError(f'本地 MP4 生成失败：{stderr.decode(errors="replace")[-500:]}', code='LOCAL_VIDEO_ENCODE_FAILED')
    except Exception:
        if process.poll() is None:
            process.kill()
        process.wait()
        raise
    return {
        'artifact_url': f'/media/generated/{filename}',
        'artifact_filename': filename,
        'poster_url': f'/media/generated/{output.stem}.jpg',
        'media_type': 'video/mp4',
        'duration_sec': duration,
        'width': width,
        'height': height,
        'shot_count': len(shots),
        'label': 'MOCK · LOCAL ONLY',
    }
