"""Project-owned references stay local until a confirmed generation submission."""
import base64
import hashlib
import os
from pathlib import Path
import re
import subprocess

import imageio_ffmpeg
from PIL import Image

from .repository import connect


def invalid(message):
    from .providers import ProviderError
    return ProviderError(message, code='INVALID_REFERENCE_ASSET')


def read_asset(project_id, asset_id, kind=None):
    with connect() as db:
        row = db.execute('SELECT * FROM assets WHERE id=? AND project_id=?', (asset_id, project_id)).fetchone()
    if row is None or (kind and not row['media_type'].startswith(kind + '/')):
        raise invalid('参考素材不存在、类型不符或不属于当前项目')
    root = (Path(os.environ.get('FRAMEFORGE_DATA', str(Path(__file__).resolve().parents[3] / 'data'))) / 'media').resolve()
    if not row['url'].startswith('/media/'):
        raise invalid('参考素材地址无效')
    path = (root / row['url'].removeprefix('/media/')).resolve()
    if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size > 15 * 1024 * 1024:
        raise invalid('参考素材文件不可读取或超过 15MB')
    return row, path, path.read_bytes()


def inspect_media(path, media_type):
    if media_type.startswith('image/'):
        try:
            with Image.open(path) as image:
                width, height = image.size
                image.verify()
                if min(width, height) < 256 or max(width, height) > 5760 or not 0.4 <= width / height <= 2.5:
                    raise invalid('参考图片短边需 ≥256px，长边 ≤5760px，宽高比需在 0.4–2.5 之间')
        except (OSError, ValueError, Image.DecompressionBombError):
            raise invalid('无法读取参考图片') from None
        return 0.0
    try:
        result = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-hide_banner', '-protocol_whitelist', 'file,pipe', '-i', str(path), '-t', '0.1', '-f', 'null', '-'], capture_output=True, timeout=15)
        info = result.stderr.decode(errors='replace')
        match = re.search(r'Duration: (\d+):(\d+):(\d+\.\d+)', info)
        if result.returncode or not match or ('Video:' if media_type.startswith('video/') else 'Audio:') not in info:
            raise invalid('无法读取参考素材的实际时长')
        hours, minutes, seconds = map(float, match.groups())
        duration = hours * 3600 + minutes * 60 + seconds
        if not 2 <= duration <= 15:
            raise invalid('每段参考音视频时长需在 2–15 秒之间')
        if media_type.startswith('video/'):
            size = re.search(r'Video:.*?\b(\d{2,5})x(\d{2,5})\b', info)
            fps = re.search(r'Video:.*?([\d.]+) fps', info)
            if not size or not fps or min(map(int, size.groups())) < 256 or max(map(int, size.groups())) > 1536 or not 23.976 <= float(fps[1]) <= 60:
                raise invalid('参考视频需短边 ≥256px、长边 ≤1536px、帧率 23.976–60fps')
        return duration
    except (OSError, subprocess.TimeoutExpired):
        raise invalid('参考素材检测失败，请重试或更换文件') from None


def prepare_references(project_id, parameters):
    prepared = {k: v for k, v in parameters.items() if not k.startswith('_')}
    prepared['_project_id'] = project_id
    for field, kind, maximum in [('images', 'image', 9), ('videos', 'video', 3), ('audios', 'audio', 3)]:
        ids = prepared.pop(kind + '_asset_ids', [])
        if not isinstance(ids, list) or len(ids) > maximum or any(not isinstance(x, str) for x in ids) or len(set(ids)) != len(ids):
            raise invalid('参考素材数量或选择格式无效')
        refs = prepared.get(field, [])
        if ids and refs:
            raise invalid('同一种参考素材不能同时使用文件和网址')
        if not isinstance(refs, list) or any(isinstance(x, str) and x.startswith(('asset:', 'data:')) for x in refs):
            raise invalid('本地素材请通过项目素材选择')
        duration = 0.0
        tokens = []
        for asset_id in ids:
            row, path, data = read_asset(project_id, asset_id, kind)
            duration += inspect_media(path, row['media_type'])
            tokens.append(f'asset://{asset_id}/{hashlib.sha256(data).hexdigest()}')
        if duration > 15.01:
            raise invalid('同一类型的参考音视频合计不能超过 15 秒')
        if tokens:
            prepared[field] = tokens
        if field == 'videos' and ids:
            prepared['video_total_duration_sec'] = round(duration, 3)
    return prepared


def wire_references(parameters, params, estimate=False):
    result = dict(params)
    def resolve(ref):
        if not ref.startswith('asset://'):
            return ref
        try:
            asset_id, digest = ref.removeprefix('asset://').split('/')
        except ValueError:
            raise invalid('参考素材标识无效') from None
        row, _, data = read_asset(parameters.get('_project_id'), asset_id)
        if hashlib.sha256(data).hexdigest() != digest:
            raise invalid('参考文件已变化，请重新估价')
        if estimate:
            # Estimator counts refs; no private media bytes transmitted before confirmation.
            return f'https://frameforge.invalid/reference/{asset_id}'
        return f'data:{row["media_type"]};base64,' + base64.b64encode(data).decode('ascii')
    for field in ('images', 'videos', 'audios'):
        if field in result:
            result[field] = [resolve(ref) for ref in result[field]]
    if 'end_image_url' in result:
        result['end_image_url'] = resolve(result['end_image_url'])
    return result
