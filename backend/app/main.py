"""FrameForge Studio local workbench with server-managed model providers."""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager, asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .settings import load_server_config
load_server_config()

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get('FRAMEFORGE_DATA', str(ROOT / 'data')))
DATA_DIR.mkdir(parents=True, exist_ok=True)
MEDIA_DIR = DATA_DIR / 'media'
MEDIA_DIR.mkdir(parents=True, exist_ok=True)
DB = DATA_DIR / 'studio.sqlite3'
FRONTEND = ROOT / 'frontend'
FRONTEND_DIST = Path(os.environ.get('FRAMEFORGE_FRONTEND_DIST', str(FRONTEND / 'dist')))

app = FastAPI(title='FrameForge Studio', version='0.3.3', description='Local creative workspace; real video requires server configuration and per-order approval.')
STATIC_ROOT = FRONTEND_DIST if FRONTEND_DIST.exists() else FRONTEND
app.mount('/static', StaticFiles(directory=str(STATIC_ROOT)), name='static')
app.mount('/media', StaticFiles(directory=str(MEDIA_DIR)), name='media')


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def new_id():
    return str(uuid.uuid4())


@contextmanager
def database():
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def as_dict(row):
    return dict(row) if row is not None else None


def event(db, project_id: str, kind: str, message: str):
    if 'snapshot_manual_content' in globals():
        snapshot_manual_content(db, project_id)
    db.execute('INSERT INTO events(id, project_id, kind, message, created_at) VALUES(?,?,?,?,?)',
               (new_id(), project_id, kind, message, utcnow()))


def must_project(db, project_id: str):
    row = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
    if row is None:
        raise HTTPException(404, '项目不存在')
    return as_dict(row)


def detailed(db, project_id: str):
    p = must_project(db, project_id)
    p['generation_settings'] = read_settings(db, project_id)
    p['shots'] = [as_dict(x) for x in db.execute('SELECT * FROM shots WHERE project_id=? ORDER BY sort_order, created_at', (project_id,))]
    p['assets'] = [as_dict(x) for x in db.execute('SELECT * FROM assets WHERE project_id=? ORDER BY created_at DESC', (project_id,))]
    p['events'] = [as_dict(x) for x in db.execute('SELECT * FROM events WHERE project_id=? ORDER BY created_at DESC LIMIT 20', (project_id,))]
    return p


def make_demo_script(project: dict) -> str:
    """Deterministic placeholder text: never presented as a model response."""
    idea = project['concept'].strip().rstrip('。')
    title = project['title']
    return (f'《{title}》 · 演示剧本草案\n'
            f'类型：{project["genre"]}  |  美术：{project["visual_style"]}  |  画幅：{project["aspect_ratio"]}\n\n'
            f'【故事命题】\n{idea}。\n\n'
            '【第一幕 · 建立】\n镜头从环境切入，交代主人公、地点与故事基调。\n'
            '旁白：每一个故事，都从一个微小的选择开始。\n\n'
            '【第二幕 · 变化】\n主人公面对一项意料之外的挑战。通过动作、表情与景别变化推进情绪。\n'
            '对白：也许，答案就在眼前。\n\n'
            '【第三幕 · 收束】\n情节迎来转折，镜头回到故事主题，以一个有记忆点的画面结束。\n'
            '旁白：改变世界的，有时只是愿意向前的一步。\n\n'
            '【制作提示】\n此草案由固定规则模板填充，用于验证编辑、审批和分镜流程。'
            '它不是大模型生成结果；需要人工改写后才可用于正式制作。')


def make_demo_shots(project: dict) -> list[dict]:
    seed = project['concept'].strip()[:64]
    entries = [
        ('序章 · 建立世界', '宽广场景建立故事的时间、空间和气氛', '缓慢推近', 5),
        ('人物 · 进入故事', '主角登场，以眼神和动作表现情绪', '中景跟拍', 5),
        ('冲突 · 情绪推进', '关键细节触发变化，画面节奏加快', '特写切换', 6),
        ('尾声 · 留下余韵', '以具有象征意义的画面收束主题', '缓慢拉远', 5),
    ]
    return [
        dict(id=new_id(), project_id=project['id'], sort_order=i + 1, title=title,
             description=desc, prompt=f'主题参考：{seed}；{desc}；{project["visual_style"]}；{project["aspect_ratio"]}；保持角色一致性',
             camera=camera, duration_sec=secs, status='draft', created_at=utcnow())
        for i, (title, desc, camera, secs) in enumerate(entries)
    ]


def init_db():
    with database() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS projects (
          id TEXT PRIMARY KEY, title TEXT NOT NULL, concept TEXT NOT NULL,
          genre TEXT NOT NULL, visual_style TEXT NOT NULL, aspect_ratio TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'draft', script TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS shots (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          sort_order INTEGER NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
          prompt TEXT NOT NULL DEFAULT '', camera TEXT NOT NULL DEFAULT '',
          duration_sec INTEGER NOT NULL DEFAULT 5, status TEXT NOT NULL DEFAULT 'draft',
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS assets (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          filename TEXT NOT NULL, media_type TEXT NOT NULL, url TEXT NOT NULL,
          size_bytes INTEGER NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS events (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          kind TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_events_project ON events(project_id, created_at);
        CREATE INDEX IF NOT EXISTS ix_shots_project ON shots(project_id, sort_order);
        ''')
        count = db.execute('SELECT COUNT(*) FROM projects').fetchone()[0]
        if count == 0:
            pid = new_id(); now = utcnow()
            db.execute('''INSERT INTO projects(id,title,concept,genre,visual_style,aspect_ratio,status,script,created_at,updated_at,revision)
              VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
              (pid, '霓虹街角的最后一杯咖啡', '一个深夜咖啡师与迷路机器人相遇的温暖短片',
               '动画短片', '电影质感 3D', '16:9', 'storyboard_review', '', now, now, 2))
            p = must_project(db,pid)
            db.execute('UPDATE projects SET script=? WHERE id=?', (make_demo_script(p),pid))
            for s in make_demo_shots(p):
                db.execute('''INSERT INTO shots(id,project_id,sort_order,title,description,prompt,camera,duration_sec,status,created_at)
                  VALUES(:id,:project_id,:sort_order,:title,:description,:prompt,:camera,:duration_sec,:status,:created_at)''', s)
            event(db, pid, 'demo', '创建示例项目，演示剧本与分镜已准备好（非真实模型生成）')


init_db()

# P2 schema is additive and runs after the V0.1 tables are present. The legacy
# routes below remain the compatibility surface for existing clients/data.
from .p2.repository import init_schema as init_p2_schema
from .p2.api import router as p2_router
from .p3.repository import init_schema as init_p3_schema
from .p3.api import router as p3_router
from .p3.service import recover_stale_tasks
from .workspace import GenerationSettings, read_settings, write_settings, snapshot_manual_content, repair_workflow_projections, init_schema as init_workspace_schema, router as workspace_router

init_p2_schema()
init_p3_schema()
init_workspace_schema()
repair_workflow_projections()
recover_stale_tasks()
app.include_router(p2_router, prefix='/api')
app.include_router(p3_router, prefix='/api')
from .assist.api import router as assist_router
from .assist.service import init_schema as init_assist_schema
init_assist_schema()
app.include_router(assist_router, prefix='/api')
from .visual_assets.repository import init_schema as init_visual_assets_schema
from .visual_assets.api import router as visual_assets_router
init_visual_assets_schema()
app.include_router(visual_assets_router, prefix='/api')
from .production.repository import init_schema as init_production_schema
from .production.api import router as production_router
from .exports.repository import init_schema as init_export_schema
from .exports.api import router as export_router
from .exports import service as export_service
init_production_schema()
init_export_schema()
app.include_router(production_router, prefix='/api')
app.include_router(export_router, prefix='/api')


@asynccontextmanager
async def runtime_lifespan(application):
    import asyncio
    from .p3.monitor import monitor_tasks
    export_service.recover_interrupted()
    export_service.start()
    monitor = asyncio.create_task(monitor_tasks())
    try:
        yield
    finally:
        await asyncio.to_thread(export_service.stop)
        monitor.cancel()
        try:
            await monitor
        except asyncio.CancelledError:
            pass


app.router.lifespan_context = runtime_lifespan
app.include_router(workspace_router, prefix='/api')
from .workflows.repository import init_schema as init_canvas_schema
from .workflows.api import router as canvas_router
init_canvas_schema()
app.include_router(canvas_router, prefix='/api')


class ProjectCreate(BaseModel):
    generation_settings: GenerationSettings = Field(default_factory=GenerationSettings)
    title: str = Field(min_length=1, max_length=90)
    concept: str = Field(min_length=3, max_length=3000)
    genre: str = Field(default='动画短片', max_length=40)
    visual_style: str = Field(default='电影质感 3D', max_length=80)
    aspect_ratio: str = Field(default='16:9', pattern=r'^(16:9|9:16|1:1|4:3)$')


class ProjectUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=90)
    concept: str | None = Field(default=None, min_length=3, max_length=3000)
    genre: str | None = Field(default=None, max_length=40)
    visual_style: str | None = Field(default=None, max_length=80)
    aspect_ratio: str | None = Field(default=None, pattern=r'^(16:9|9:16|1:1|4:3)$')


class ScriptUpdate(BaseModel):
    script: str = Field(min_length=10, max_length=40000)


class ShotCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default='', max_length=2000)
    prompt: str = Field(default='', max_length=6000)
    camera: str = Field(default='固定机位', max_length=100)
    duration_sec: int = Field(default=5, ge=1, le=30)


class ShotUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    prompt: str | None = Field(default=None, max_length=6000)
    camera: str | None = Field(default=None, max_length=100)
    duration_sec: int | None = Field(default=None, ge=1, le=30)


@app.get('/')
def frontend():
    entrypoint = FRONTEND_DIST / 'index.html' if FRONTEND_DIST.exists() else FRONTEND / 'index.html'
    return FileResponse(entrypoint)


@app.get('/api/health')
def health():
    from .p3.ningke import credential
    return {'ok': True, 'version': '0.3.3', 'mode': 'local-workbench', 'frontend': 'react-vite', 'ai_video_enabled': bool(credential()), 'video_provider': 'ningke/minimax-h3', 'paid_confirmation_required': True}


@app.get('/api/projects')
def list_projects():
    with database() as db:
        result = [as_dict(x) for x in db.execute('SELECT * FROM projects ORDER BY updated_at DESC')]
        for p in result:
            p['shot_count'] = db.execute('SELECT COUNT(*) FROM shots WHERE project_id=?', (p['id'],)).fetchone()[0]
        return result


@app.post('/api/projects', status_code=201)
def create_project(body: ProjectCreate):
    pid = new_id(); now = utcnow()
    with database() as db:
        db.execute('''INSERT INTO projects(id,title,concept,genre,visual_style,aspect_ratio,status,script,created_at,updated_at,revision)
          VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
          (pid,body.title,body.concept,body.genre,body.visual_style,body.aspect_ratio,'draft','',now,now,1))
        write_settings(db, pid, body.generation_settings)
        event(db,pid,'created','创建项目，等待编写剧本')
        return detailed(db,pid)


@app.get('/api/projects/{project_id}')
def get_project(project_id: str):
    with database() as db:
        return detailed(db,project_id)


@app.patch('/api/projects/{project_id}')
def update_project(project_id: str, body: ProjectUpdate):
    patch = body.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(400,'没有需要更新的字段')
    with database() as db:
        existing = must_project(db,project_id)
        snapshot_manual_content(db, project_id)
        # A no-op form submission must not invalidate approved content.
        patch = {key: value for key, value in patch.items() if existing[key] != value}
        if not patch:
            return detailed(db,project_id)
        # Updating a creative brief after script drafting invalidates downstream approvals.
        invalidates = any(k in patch for k in ('concept','visual_style','aspect_ratio','genre'))
        if invalidates:
            patch['status'] = 'draft'
            patch['script'] = ''
            db.execute('DELETE FROM shots WHERE project_id=?', (project_id,))
        patch['updated_at'] = utcnow()
        patch['revision'] = db.execute('SELECT revision FROM projects WHERE id=?',(project_id,)).fetchone()[0] + 1
        assigns = ', '.join(f'{k}=?' for k in patch)
        db.execute(f'UPDATE projects SET {assigns} WHERE id=?',(*patch.values(), project_id))
        event(db, project_id, 'updated', '修改创作需求，下游待重新确认' if invalidates else '更新项目')
        return detailed(db,project_id)


@app.delete('/api/projects/{project_id}', status_code=204)
def delete_project(project_id: str):
    with database() as db:
        must_project(db,project_id)
        db.execute('DELETE FROM projects WHERE id=?',(project_id,))


@app.post('/api/projects/{project_id}/script/demo')
def demo_script(project_id: str):
    with database() as db:
        p = must_project(db,project_id)
        snapshot_manual_content(db, project_id)
        if p['status'] != 'draft':
            raise HTTPException(409,'当前阶段不能重新生成演示剧本，请新建项目或修改创作需求')
        db.execute('UPDATE projects SET script=?, status=?, updated_at=?, revision=revision+1 WHERE id=?',
                   (make_demo_script(p),'script_review',utcnow(),project_id))
        event(db,project_id,'script','已创建规则模板演示剧本（非大模型生成）')
        return detailed(db,project_id)


@app.put('/api/projects/{project_id}/script')
def save_script(project_id: str, body: ScriptUpdate):
    with database() as db:
        existing = must_project(db,project_id)
        snapshot_manual_content(db, project_id)
        if existing['script'] == body.script:
            return detailed(db,project_id)
        db.execute('DELETE FROM shots WHERE project_id=?',(project_id,))
        db.execute('UPDATE projects SET script=?, status=?, updated_at=?, revision=revision+1 WHERE id=?',
                   (body.script,'script_review',utcnow(),project_id))
        event(db,project_id,'script','保存剧本，下游分镜审批已重置')
        return detailed(db,project_id)


@app.post('/api/projects/{project_id}/script/import')
async def import_script(project_id: str, file: UploadFile = File(...)):
    """Import a user-owned screenplay as text and create a reviewable version."""
    allowed = {'.txt', '.md', '.fountain', '.fdx', '.json'}
    suffix = Path(file.filename or '').suffix.lower()
    if suffix not in allowed:
        raise HTTPException(415, '暂支持 .txt、.md、.fountain、.fdx、.json 剧本文件')
    raw = await file.read()
    if len(raw) > 4 * 1024 * 1024:
        raise HTTPException(413, '剧本文件不能超过 4 MB')
    try:
        script = raw.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise HTTPException(422, '剧本文件需要使用 UTF-8 编码') from exc
    if len(script.strip()) < 10:
        raise HTTPException(422, '剧本内容太短，至少需要 10 个字符')
    with database() as db:
        must_project(db, project_id)
        snapshot_manual_content(db, project_id)
        db.execute('DELETE FROM shots WHERE project_id=?',(project_id,))
        db.execute('UPDATE projects SET script=?, status=?, updated_at=?, revision=revision+1 WHERE id=?',
                   (script, 'script_review', utcnow(), project_id))
        event(db, project_id, 'script', f'已导入用户剧本：{file.filename or "未命名文件"}（待人工审核）')
        return detailed(db, project_id)


@app.post('/api/projects/{project_id}/script/approve')
def approve_script(project_id: str):
    with database() as db:
        p = must_project(db,project_id)
        snapshot_manual_content(db, project_id)
        if p['status'] != 'script_review' or len(p['script'].strip()) < 10:
            raise HTTPException(409,'必须先保存至少 10 字的剧本，再执行审批')
        db.execute('DELETE FROM shots WHERE project_id=?',(project_id,))
        for s in make_demo_shots(p):
            db.execute('''INSERT INTO shots(id,project_id,sort_order,title,description,prompt,camera,duration_sec,status,created_at)
              VALUES(:id,:project_id,:sort_order,:title,:description,:prompt,:camera,:duration_sec,:status,:created_at)''',s)
        db.execute('UPDATE projects SET status=?,updated_at=?,revision=revision+1 WHERE id=?',
                   ('storyboard_review',utcnow(),project_id))
        snapshot_manual_content(db, project_id, 'script')
        event(db,project_id,'approved','剧本已人工确认，已创建四条演示分镜')
        return detailed(db,project_id)


@app.post('/api/projects/{project_id}/storyboard/approve')
def approve_storyboard(project_id: str):
    with database() as db:
        p = must_project(db,project_id)
        snapshot_manual_content(db, project_id)
        count = db.execute('SELECT COUNT(*) FROM shots WHERE project_id=?',(project_id,)).fetchone()[0]
        if p['status'] != 'storyboard_review' or not count:
            raise HTTPException(409,'分镜审批仅在分镜审核阶段且至少有一条分镜时可执行')
        db.execute('UPDATE projects SET status=?,updated_at=?,revision=revision+1 WHERE id=?',
                   ('ready_for_generation',utcnow(),project_id))
        snapshot_manual_content(db, project_id, 'storyboard')
        event(db,project_id,'approved','分镜已确认，等待下一阶段的视频模型接入')
        return detailed(db,project_id)


@app.post('/api/projects/{project_id}/shots', status_code=201)
def add_shot(project_id: str, body: ShotCreate):
    with database() as db:
        p = must_project(db,project_id)
        snapshot_manual_content(db, project_id)
        if p['status'] not in ('storyboard_review','ready_for_generation'):
            raise HTTPException(409,'请先批准剧本，再编辑分镜')
        idx = db.execute('SELECT COALESCE(MAX(sort_order),0)+1 FROM shots WHERE project_id=?',(project_id,)).fetchone()[0]
        db.execute('''INSERT INTO shots(id,project_id,sort_order,title,description,prompt,camera,duration_sec,status,created_at)
          VALUES(?,?,?,?,?,?,?,?,?,?)''', (new_id(),project_id,idx,body.title,body.description,body.prompt,body.camera,body.duration_sec,'draft',utcnow()))
        db.execute('UPDATE projects SET status=?,updated_at=?,revision=revision+1 WHERE id=?',('storyboard_review',utcnow(),project_id))
        event(db,project_id,'shot','新增分镜，需要重新确认分镜')
        return detailed(db,project_id)


@app.patch('/api/projects/{project_id}/shots/{shot_id}')
def update_shot(project_id: str, shot_id: str, body: ShotUpdate):
    patch = body.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(400,'没有需要更新的字段')
    with database() as db:
        p = must_project(db,project_id)
        snapshot_manual_content(db, project_id)
        if p['status'] not in ('storyboard_review','ready_for_generation'):
            raise HTTPException(409,'当前阶段不能编辑分镜')
        shot = db.execute('SELECT id FROM shots WHERE id=? AND project_id=?',(shot_id,project_id)).fetchone()
        if not shot:
            raise HTTPException(404,'分镜不存在')
        db.execute('UPDATE shots SET '+ ', '.join(f'{key}=?' for key in patch)+' WHERE id=? AND project_id=?',
                   (*patch.values(), shot_id,project_id))
        db.execute('UPDATE projects SET status=?,updated_at=?,revision=revision+1 WHERE id=?',('storyboard_review',utcnow(),project_id))
        event(db,project_id,'shot','修改分镜，需要重新确认分镜')
        return detailed(db,project_id)


@app.delete('/api/projects/{project_id}/shots/{shot_id}')
def delete_shot(project_id: str, shot_id: str):
    with database() as db:
        p = must_project(db,project_id)
        snapshot_manual_content(db, project_id)
        if p['status'] not in ('storyboard_review','ready_for_generation'):
            raise HTTPException(409,'当前阶段不能删除分镜')
        result=db.execute('DELETE FROM shots WHERE id=? AND project_id=?',(shot_id,project_id))
        if result.rowcount == 0:
            raise HTTPException(404,'分镜不存在')
        db.execute('UPDATE projects SET status=?,updated_at=?,revision=revision+1 WHERE id=?',('storyboard_review',utcnow(),project_id))
        event(db,project_id,'shot','移除分镜，需要重新确认分镜')
        return detailed(db,project_id)


ALLOWED_MEDIA = {'image/png','image/jpeg','image/webp','video/mp4','audio/mpeg','audio/wav'}
MAX_MEDIA_BYTES = 15 * 1024 * 1024


@app.post('/api/projects/{project_id}/assets', status_code=201)
async def upload_asset(project_id: str, file: UploadFile = File(...)):
    if file.content_type not in ALLOWED_MEDIA:
        raise HTTPException(415,'仅支持 PNG/JPEG/WebP/MP4/MP3/WAV 文件')
    with database() as db:
        must_project(db,project_id)
    payload = await file.read(MAX_MEDIA_BYTES + 1)
    if len(payload) > MAX_MEDIA_BYTES:
        raise HTTPException(413,'单个素材不得超过 15 MB（演示环境限制）')
    ext = {'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp',
           'video/mp4':'.mp4','audio/mpeg':'.mp3','audio/wav':'.wav'}[file.content_type]
    ident = new_id()
    (MEDIA_DIR / (ident + ext)).write_bytes(payload)
    with database() as db:
        # Do not use the submitted filename as a filesystem path.
        db.execute('''INSERT INTO assets(id,project_id,filename,media_type,url,size_bytes,created_at)
          VALUES(?,?,?,?,?,?,?)''', (ident,project_id,Path(file.filename or '未命名素材').name[:180],
           file.content_type,'/media/'+ident+ext,len(payload),utcnow()))
        event(db,project_id,'asset','上传项目素材')
        return detailed(db,project_id)


class NoteCreate(BaseModel):
    text: str = Field(min_length=1, max_length=3000)


@app.post('/api/projects/{project_id}/notes', status_code=201)
def add_note(project_id: str, body: NoteCreate):
    with database() as db:
        must_project(db,project_id)
        event(db,project_id,'note','创意备注：'+body.text)
        return detailed(db,project_id)
