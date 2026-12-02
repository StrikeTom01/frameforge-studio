"""Offline FFmpeg rendering, with project-bound immutable source fingerprints."""
import hashlib
import json
import math
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

import imageio_ffmpeg
from . import repository as repo

_pool = None
_lifecycle_lock = threading.Lock()
_shutdown = threading.Event()
_processes = set()
FORMATS = 'mov,matroska,webm,avi,mp3,wav,flac,ogg,aac'
MAX_ATTEMPTS = 3


def ffmpeg():
    return imageio_ffmpeg.get_ffmpeg_exe()


def frame_duration(clip):
    """30fps timeline: one explicit nearest-frame duration, shared by audio/video."""
    return max(1, math.floor((clip['out_sec'] - clip['in_sec']) * 30 + 0.5)) / 30


def input_args(path):
    # Reject playlists and network protocols even if disguised with a video extension.
    return ['-protocol_whitelist', 'file,pipe', '-format_whitelist', FORMATS, '-i', str(path)]


def run(args, timeout=180):
    proc = None
    try:
        with _lifecycle_lock:
            if _shutdown.is_set():
                raise ValueError('导出服务正在停止，请稍后手动恢复')
            proc = subprocess.Popen([ffmpeg(), '-hide_banner', '-nostdin', '-y', '-threads', '2', *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            _processes.add(proc)
        stdout, stderr = proc.communicate(timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        if proc is not None:
            proc.kill()
            proc.communicate()
        raise ValueError('FFmpeg不可用或处理超时') from exc
    finally:
        if proc is not None:
            with _lifecycle_lock:
                _processes.discard(proc)
    if _shutdown.is_set():
        raise ValueError('服务停止，需手动恢复导出')
    if proc.returncode:
        raise ValueError('FFmpeg处理失败: ' + stderr.decode('utf-8', 'replace')[-1600:])
    return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)


def probe(path):
    proc = run(['-v', 'info', *input_args(path), '-t', '0', '-f', 'null', '-'], timeout=30)
    text = proc.stderr.decode('utf-8', 'replace')
    duration = re.search(r'Duration: (\d+):(\d+):(\d+(?:\.\d+)?)', text)
    if not duration:
        raise ValueError('媒体没有有效时长')
    seconds = int(duration[1]) * 3600 + int(duration[2]) * 60 + float(duration[3])
    video = re.search(r'Stream[^\n]+Video:[^\n]+', text)
    dimensions = re.search(r'(?<!\d)(\d{2,5})x(\d{2,5})(?!\d)', video[0]) if video else None
    if not math.isfinite(seconds) or seconds <= 0 or seconds > 86400:
        raise ValueError('媒体时长无效或超出一天')
    return {'duration': seconds, 'has_video': bool(video), 'has_audio': bool(re.search(r'Stream[^\n]+Audio:', text)),
            'width': int(dimensions[1]) if dimensions else 0, 'height': int(dimensions[2]) if dimensions else 0}


def local_path(url):
    if not isinstance(url, str) or not url.startswith('/media/') or any(c in url for c in ('\\', '%', '?', '#', ':', '\x00')):
        raise ValueError('只允许已登记的本地媒体')
    relative = PurePosixPath(url[len('/media/'):])
    if not relative.parts or relative.is_absolute() or any(p in ('.', '..') for p in relative.parts):
        raise ValueError('不允许任意路径')
    root = (repo.DATA_DIR / 'media').resolve()
    path = (root / str(relative)).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('本地媒体缺失或路径不安全')
    return path


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_source(db, pid, asset_id=None, task_id=None, kind='video'):
    if task_id:
        task = db.execute("SELECT * FROM generation_tasks WHERE id=? AND project_id=? AND kind='video' AND status IN ('completed','succeeded')", (task_id, pid)).fetchone()
        if not task:
            raise ValueError('只能选择本项目已完成的视频任务')
        url = json.loads(task['result_json']).get('artifact_url')
        asset = db.execute('SELECT * FROM assets WHERE project_id=? AND url=?', (pid, url)).fetchone()
    else:
        asset = db.execute('SELECT * FROM assets WHERE id=? AND project_id=?', (asset_id, pid)).fetchone()
    if not asset or not asset['media_type'].startswith(kind + '/'):
        raise ValueError('素材不存在、类型不符或不属于本项目')
    # An asset tied to an unfinished/failed generation is not eligible as an upload.
    tasks = db.execute("SELECT status,result_json FROM generation_tasks WHERE project_id=? AND kind='video'", (pid,)).fetchall()
    related = [t for t in tasks if json.loads(t['result_json']).get('artifact_url') == asset['url']]
    if kind == 'video' and related and not any(t['status'] in ('completed', 'succeeded') for t in related):
        raise ValueError('关联视频任务尚未成功完成')
    path = local_path(asset['url'])
    if path.stat().st_size != asset['size_bytes'] or path.stat().st_size == 0:
        raise ValueError('媒体大小与登记信息不一致')
    meta = probe(path)
    if not meta['has_video' if kind == 'video' else 'has_audio'] or (kind == 'video' and not meta['width']):
        raise ValueError('媒体内容与素材类型不符')
    return {'asset_id': asset['id'], 'sha256': fingerprint(path), 'size_bytes': path.stat().st_size, 'kind': kind, **meta}, path


def snapshot(db, pid, body):
    sources = {}
    document = body.model_dump(exclude={'expected_version'})
    for clip in document['clips']:
        meta, _ = resolve_source(db, pid, clip.get('asset_id'), clip.get('task_id'))
        if clip['out_sec'] > meta['duration']:
            raise ValueError('裁切出点超过媒体实际时长')
        clip['asset_id'] = meta['asset_id']
        # Task choice is recorded as provenance; rendering only uses the fixed asset.
        sources[meta['asset_id']] = meta
    if document['music']:
        meta, _ = resolve_source(db, pid, document['music']['asset_id'], kind='audio')
        sources[meta['asset_id']] = meta
    return document, sources


def recover_interrupted():
    """Call ONCE at single-process startup, before accepting requests; never auto-retry."""
    with repo.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for row in db.execute("SELECT id,attempt FROM export_jobs WHERE status IN ('queued','running')").fetchall():
            db.execute("UPDATE export_attempts SET status='interrupted',error=?,updated_at=? WHERE job_id=? AND attempt=?", ('服务重启，需手动恢复', repo.now(), row['id'], row['attempt']))
        db.execute("UPDATE export_jobs SET status='interrupted',token=NULL,error=?,updated_at=? WHERE status IN ('queued','running')", ('服务重启，需手动恢复', repo.now()))


def schedule(job_id):
    global _pool
    with _lifecycle_lock:
        if _shutdown.is_set():
            return  # Durable queue is marked interrupted by stop/recovery, never lost.
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='local-export')
        _pool.submit(run_job, job_id)


def start():
    """Enable one local worker. Call after init_schema + recover_interrupted."""
    global _pool
    with _lifecycle_lock:
        _shutdown.clear()
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='local-export')


def stop():
    """Stop admissions, kill tracked FFmpeg children, and persist explicit recovery.

    Synchronous; use await asyncio.to_thread(stop) from an async lifespan.
    Must not race another start or another server process sharing the DB.
    """
    global _pool
    with _lifecycle_lock:
        _shutdown.set()
        pool, _pool = _pool, None
        processes = tuple(_processes)
    for proc in processes:
        try:
            proc.kill()
        except OSError:
            pass
    if pool:
        pool.shutdown(wait=True, cancel_futures=True)
    recover_interrupted()


def update(job_id, token, progress):
    with repo.connect() as db:
        result = db.execute("UPDATE export_jobs SET progress=?,updated_at=? WHERE id=? AND token=? AND status='running'", (progress, repo.now(), job_id, token))
        if result.rowcount != 1:
            raise ValueError('导出执行权已失效')


def run_job(job_id):
    token = repo.ident()
    with repo.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM export_jobs WHERE id=?', (job_id,)).fetchone()
        if not row or row['status'] != 'queued':
            return
        db.execute("UPDATE export_jobs SET status='running',token=?,progress=1,updated_at=? WHERE id=?", (token, repo.now(), job_id))
        db.execute("UPDATE export_attempts SET status='running',updated_at=? WHERE job_id=? AND attempt=?", (repo.now(), job_id, row['attempt']))
        version = db.execute('SELECT * FROM export_versions WHERE project_id=? AND version=?', (row['project_id'], row['version'])).fetchone()
        document, sources = json.loads(version['document_json']), json.loads(version['sources_json'])
    output = repo.output_path(job_id, row['attempt'])
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        paths = {}
        with repo.connect() as db:
            for aid, saved in sources.items():
                current, path = resolve_source(db, row['project_id'], aid, kind=saved['kind'])
                if current['sha256'] != saved['sha256']:
                    raise ValueError('素材在保存后发生变化，请保存新版本')
                # Copy verified bytes into private work directory to isolate later edits.
                copy = output.parent / (f'source-{len(paths)}' + path.suffix)
                with path.open('rb') as src, copy.open('wb') as dst:
                    import shutil
                    shutil.copyfileobj(src, dst)
                if fingerprint(copy) != saved['sha256']:
                    raise ValueError('素材复制时发生变化')
                paths[aid] = copy
        width, height = {'16:9': (1280, 720), '9:16': (720, 1280), '1:1': (720, 720)}[document['aspect_ratio']]
        clips = document['clips']
        total = sum(frame_duration(c) for c in clips)
        segments = []
        for i, clip in enumerate(clips):
            update(job_id, token, 5 + int(65 * i / len(clips)))
            source_length = clip['out_sec'] - clip['in_sec']
            length = frame_duration(clip)
            # PCM intermediates avoid per-segment AAC priming. Frame-snapped video
            # and audio durations prevent accumulated mux padding dropping late clips.
            segment = output.parent / f'segment-{i}.mkv'
            args = ['-v', 'error', '-xerror', *input_args(paths[clip['asset_id']])]
            has_audio = sources[clip['asset_id']]['has_audio']
            if not has_audio:
                args += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
            audio_input = '0:a:0' if has_audio else '1:a:0'
            audio_start = clip['in_sec'] if has_audio else 0
            filters = (f'[0:v:0]trim=start={clip["in_sec"]}:end={clip["out_sec"]},setpts=PTS-STARTPTS,'
                       f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,'
                       f'setsar=1,fps=30,tpad=stop_mode=clone:stop_duration=0.04,trim=duration={length},format=yuv420p[v];'
                       f'[{audio_input}]atrim=start={audio_start}:duration={source_length},asetpts=PTS-STARTPTS,'
                       f'aresample=48000,aformat=channel_layouts=stereo,volume={clip["volume"]},apad,atrim=duration={length}[a]')
            run(args + ['-filter_complex_threads', '1', '-filter_complex', filters, '-map', '[v]', '-map', '[a]', '-t', str(length),
                        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-threads', '2', '-c:a', 'pcm_s16le', str(segment)], timeout=max(180, int(length * 10)))
            segments.append(segment)
        update(job_id, token, 75)
        concat = output.parent / 'segments.txt'
        concat.write_text(''.join(f"file '{s.name}'\n" for s in segments), encoding='utf-8')
        args = ['-v', 'error', '-xerror', '-protocol_whitelist', 'file,pipe', '-f', 'concat', '-safe', '1', '-i', str(concat)]
        if document['music']:
            music = document['music']
            args += ['-stream_loop', '-1', *input_args(paths[music['asset_id']]), '-filter_complex_threads', '1', '-filter_complex',
                     f'[1:a:0]aresample=48000,aformat=channel_layouts=stereo,volume={music["volume"]}[m];[0:a:0][m]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]', '-map', '0:v:0', '-map', '[a]']
        else:
            args += ['-map', '0:v:0', '-map', '0:a:0']
        partial = output.parent / 'rendering.mp4'
        run(args + ['-t', str(total), '-c:v', 'copy', '-c:a', 'aac', '-ar', '48000', '-ac', '2', '-b:a', '192k', '-movflags', '+faststart', str(partial)], timeout=max(180, int(total * 5)))
        update(job_id, token, 90)
        metadata = probe(partial)
        if not metadata['has_video'] or not metadata['has_audio'] or abs(metadata['duration'] - total) > 0.15:
            raise ValueError('导出音视频或时长验证未通过')
        run(['-v', 'error', '-xerror', *input_args(partial), '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'], timeout=max(180, int(total * 5)))
        with repo.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            active = db.execute("SELECT 1 FROM export_jobs WHERE id=? AND token=? AND status='running'", (job_id, token)).fetchone()
            if not active:
                raise ValueError('导出执行权已失效')
            partial.replace(output)
            db.execute("UPDATE export_jobs SET status='succeeded',progress=100,error=NULL,token=NULL,updated_at=? WHERE id=?", (repo.now(), job_id))
            db.execute("UPDATE export_attempts SET status='succeeded',updated_at=? WHERE job_id=? AND attempt=?", (repo.now(), job_id, row['attempt']))
    except Exception as exc:
        error = str(exc)[:2000]
        # Store useful failure evidence without returning server filesystem paths.
        error = error.replace(str(repo.DATA_DIR), '<local-data>')
        status = 'interrupted' if _shutdown.is_set() else 'failed'
        with repo.connect() as db:
            changed = db.execute("UPDATE export_jobs SET status=?,error=?,token=NULL,updated_at=? WHERE id=? AND token=? AND status='running'", (status, error, repo.now(), job_id, token))
            if changed.rowcount:
                db.execute("UPDATE export_attempts SET status=?,error=?,updated_at=? WHERE job_id=? AND attempt=?", (status, error, repo.now(), job_id, row['attempt']))
    finally:
        # Keep only verified output; intermediate copies are never public assets.
        if output.parent.exists():
            for path in output.parent.iterdir():
                if path.is_file() and path.name != 'output.mp4':
                    path.unlink(missing_ok=True)
