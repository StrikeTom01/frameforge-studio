import asyncio
import hashlib
import json
import sqlite3
from fastapi import HTTPException
from ..p2.repository import connect, ident, now
from ..p3.providers import ProviderError
from ..workspace import snapshot_manual_content
from .catalog import select_model
from .domain import DraftCreate, DraftApply, QuickCreate, DocumentSave
from .provider import generate, validate_content


def init_schema():
    with connect() as db:
        db.executescript('''
          CREATE TABLE IF NOT EXISTS assistant_drafts (
            id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, request_hash TEXT NOT NULL,
            project_id TEXT REFERENCES projects(id) ON DELETE CASCADE, project_revision INTEGER,
            model_id TEXT NOT NULL, purpose TEXT NOT NULL, input TEXT NOT NULL, instruction TEXT NOT NULL,
            status TEXT NOT NULL, content TEXT NOT NULL DEFAULT '', data_json TEXT NOT NULL DEFAULT '{}',
            error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            applied_at TEXT, apply_hash TEXT);
          CREATE INDEX IF NOT EXISTS ix_assistant_project ON assistant_drafts(project_id,created_at);
          CREATE TABLE IF NOT EXISTS creative_documents (
            id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            purpose TEXT NOT NULL, content TEXT NOT NULL, version INTEGER NOT NULL,
            project_revision INTEGER NOT NULL, source_draft_id TEXT REFERENCES assistant_drafts(id),
            created_at TEXT NOT NULL, UNIQUE(project_id,purpose,version));
          CREATE TABLE IF NOT EXISTS quick_project_requests (
            request_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL,
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE);
        ''')
        db.execute("UPDATE assistant_drafts SET status='interrupted',error=?,updated_at=? WHERE status='running'",
                   ('上次服务中断，结果未知；不会自动再次调用模型。请检查历史后主动新建草稿。', now()))


def payload(row):
    result = dict(row)
    result['data'] = json.loads(result.pop('data_json'))
    result.pop('request_hash', None)
    result.pop('apply_hash', None)
    return result


def get_draft(draft_id):
    with connect() as db:
        row = db.execute('SELECT * FROM assistant_drafts WHERE id=?', (draft_id,)).fetchone()
        if not row:
            raise HTTPException(404, '生成草稿不存在')
        return payload(row)


def get_request(request_id):
    with connect() as db:
        row = db.execute('SELECT * FROM assistant_drafts WHERE request_id=?', (request_id,)).fetchone()
        if not row:
            raise HTTPException(404, '尚未查到此操作记录；可用原操作标识再次提交，不要新建重复订单')
        return payload(row)


def list_drafts(project_id=None, purpose=None):
    with connect() as db:
        if project_id and not db.execute('SELECT 1 FROM projects WHERE id=?', (project_id,)).fetchone():
            raise HTTPException(404, '项目不存在')
        query = 'SELECT * FROM assistant_drafts WHERE project_id IS ?'
        params = [project_id]
        if purpose:
            query += ' AND purpose=?'
            params.append(purpose)
        query += ' ORDER BY created_at DESC,rowid DESC LIMIT 50'
        return [payload(r) for r in db.execute(query, params)]


def documents(project_id):
    with connect() as db:
        if not db.execute('SELECT 1 FROM projects WHERE id=?', (project_id,)).fetchone():
            raise HTTPException(404, '项目不存在')
        return [dict(row) for row in db.execute('''SELECT d.* FROM creative_documents d
            WHERE d.project_id=? AND d.version=(SELECT MAX(x.version) FROM creative_documents x
              WHERE x.project_id=d.project_id AND x.purpose=d.purpose) ORDER BY d.purpose''', (project_id,))]


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def save_document(project_id, purpose, body: DocumentSave):
    if purpose not in {'character', 'scene'} or not body.content.strip():
        raise HTTPException(422, '请选择角色或场景并填写内容')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        project = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
        if not project:
            raise HTTPException(404, '项目不存在')
        if project['revision'] != body.expected_revision:
            raise HTTPException(409, '项目已变化，请刷新后合并制作设定')
        existing = db.execute('SELECT * FROM creative_documents WHERE project_id=? AND purpose=? ORDER BY version DESC LIMIT 1', (project_id, purpose)).fetchone()
        if existing and existing['content'] == body.content.strip():
            return project_id
        revision, timestamp = project['revision'] + 1, now()
        snapshot_manual_content(db, project_id)
        db.execute('INSERT INTO creative_documents VALUES(?,?,?,?,?,?,NULL,?)',
                   (ident(), project_id, purpose, body.content.strip(), existing['version'] + 1 if existing else 1, revision, timestamp))
        has_shots = db.execute('SELECT 1 FROM shots WHERE project_id=?', (project_id,)).fetchone()
        status = 'storyboard_review' if has_shots else ('script_review' if project['script'] else 'draft')
        db.execute('UPDATE projects SET status=?,revision=?,updated_at=? WHERE id=?', (status, revision, timestamp, project_id))
        snapshot_manual_content(db, project_id)
        db.execute('INSERT INTO events VALUES(?,?,?,?,?)', (ident(), project_id, 'design', f'保存{purpose}制作设定，保留版本并重置下游审核', timestamp))
        return project_id


async def create_draft(body: DraftCreate):
    request_hash = digest(body.model_dump(exclude={'request_id'}))
    with connect() as db:
        existing = db.execute('SELECT * FROM assistant_drafts WHERE request_id=?', (body.request_id,)).fetchone()
        if existing:
            if existing['request_hash'] != request_hash:
                raise HTTPException(409, '该操作标识已用于另一份输入，不能覆盖或重复计费')
            return payload(existing)
        project = None
        if body.project_id:
            project = db.execute('SELECT * FROM projects WHERE id=?', (body.project_id,)).fetchone()
            if not project:
                raise HTTPException(404, '项目不存在')
        context = {k: project[k] for k in ('title', 'concept', 'visual_style', 'aspect_ratio')} if project else {}
        if project:
            context['script'] = project['script'][:20000]
            context['production_notes'] = [{k: row[k] for k in ('purpose', 'content')} for row in db.execute('''SELECT d.* FROM creative_documents d
                WHERE d.project_id=? AND d.version=(SELECT MAX(x.version) FROM creative_documents x WHERE x.project_id=d.project_id AND x.purpose=d.purpose)''', (body.project_id,))]
    model = await select_model(body.model_id)
    if model['external'] and not body.confirm_usage:
        raise HTTPException(409, '请确认使用所选文字模型生成，本次调用按实际 tokens 计费')
    draft_id = ident()
    timestamp = now()
    try:
        with connect() as db:
            db.execute('''INSERT INTO assistant_drafts(id,request_id,request_hash,project_id,project_revision,
                       model_id,purpose,input,instruction,status,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,'running',?,?)''',
                       (draft_id, body.request_id, request_hash, body.project_id, project['revision'] if project else None,
                        body.model_id, body.purpose, body.input, body.instruction, timestamp, timestamp))
    except sqlite3.IntegrityError:
        with connect() as db:
            existing = db.execute('SELECT * FROM assistant_drafts WHERE request_id=?', (body.request_id,)).fetchone()
            if existing and existing['request_hash'] == request_hash:
                return payload(existing)
        raise HTTPException(409, '项目或操作状态已变化，请重新读取') from None
    try:
        content, data = await generate(body.model_id, body.purpose, body.input, body.instruction, context)
        from ..p3.ningke import credential
        if credential() and credential() in content:
            raise ProviderError('模型返回了不可展示的内容，未采用草稿', code='INVALID_ASSIST_OUTPUT')
        with connect() as db:
            db.execute("UPDATE assistant_drafts SET status='completed',content=?,data_json=?,updated_at=? WHERE id=? AND status='running'",
                       (content, json.dumps(data, ensure_ascii=False), now(), draft_id))
    except asyncio.CancelledError:
        with connect() as db:
            db.execute("UPDATE assistant_drafts SET status='interrupted',error=?,updated_at=? WHERE id=?",
                       ('请求已中断，计费和结果可能未返回；不会自动重试。', now(), draft_id))
        raise
    except Exception as error:
        from ..p3.ningke import safe_error
        message = safe_error(str(error)) if isinstance(error, ProviderError) else '生成异常，未覆盖原内容；不会自动重试。'
        # Never propagate request bodies, headers, arbitrary exception strings.
        with connect() as db:
            db.execute("UPDATE assistant_drafts SET status='failed',error=?,data_json=?,updated_at=? WHERE id=?",
                       (message[:400], json.dumps({'failure_code': error.code if isinstance(error, ProviderError) else 'ASSIST_INTERNAL_ERROR'}), now(), draft_id))
    return get_draft(draft_id)


def apply_draft(draft_id, body: DraftApply):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM assistant_drafts WHERE id=?', (draft_id,)).fetchone()
        if not row:
            raise HTTPException(404, '生成草稿不存在')
        if row['status'] != 'completed' or not row['project_id']:
            raise HTTPException(409, '只有项目内已完成的草稿可以采用')
        if row['purpose'] not in {'script', 'storyboard', 'character', 'scene'}:
            raise HTTPException(422, '此类草稿请采用到输入框，再由你保存')
        apply_hash = digest(body.model_dump())
        if row['applied_at']:
            if row['apply_hash'] != apply_hash:
                raise HTTPException(409, '此草稿已采用；继续修改请新建草稿或使用编辑器')
            return row['project_id']
        project = db.execute('SELECT * FROM projects WHERE id=?', (row['project_id'],)).fetchone()
        if not project or project['revision'] != body.expected_revision or row['project_revision'] != body.expected_revision:
            raise HTTPException(409, '项目已变化，保留了草稿；请基于当前版本重新生成或手工合并')
        content = body.content if body.content is not None else row['content']
        try:
            content, data = validate_content(row['purpose'], content)
        except ProviderError as error:
            raise HTTPException(422, str(error)) from None
        if row['purpose'] == 'script' and len(content) < 10:
            raise HTTPException(422, '剧本至少需要十个字符')
        if row['purpose'] == 'storyboard' and project['status'] not in {'storyboard_review', 'ready_for_generation'}:
            raise HTTPException(409, '请先保存并批准剧本，再采用分镜草稿')
        pid = project['id']
        revision = project['revision'] + 1
        timestamp = now()
        snapshot_manual_content(db, pid)
        if row['purpose'] == 'script':
            db.execute('DELETE FROM shots WHERE project_id=?', (pid,))
            db.execute("UPDATE projects SET script=?,status='script_review',revision=?,updated_at=? WHERE id=?", (content, revision, timestamp, pid))
        elif row['purpose'] == 'storyboard':
            db.execute('DELETE FROM shots WHERE project_id=?', (pid,))
            for i, shot in enumerate(data['shots']):
                db.execute('INSERT INTO shots(id,project_id,sort_order,title,description,prompt,camera,duration_sec,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                           (ident(), pid, i + 1, shot['title'], shot['description'], shot['prompt'], shot['camera'], shot['duration_sec'], 'draft', timestamp))
            db.execute("UPDATE projects SET status='storyboard_review',revision=?,updated_at=? WHERE id=?", (revision, timestamp, pid))
        else:
            version = db.execute('SELECT COALESCE(MAX(version),0)+1 FROM creative_documents WHERE project_id=? AND purpose=?', (pid, row['purpose'])).fetchone()[0]
            db.execute('INSERT INTO creative_documents VALUES(?,?,?,?,?,?,?,?)', (ident(), pid, row['purpose'], content, version, revision, draft_id, timestamp))
            has_shots = db.execute('SELECT 1 FROM shots WHERE project_id=?', (pid,)).fetchone()
            status = 'storyboard_review' if has_shots else ('script_review' if project['script'] else 'draft')
            db.execute('UPDATE projects SET status=?,revision=?,updated_at=? WHERE id=?', (status, revision, timestamp, pid))
        snapshot_manual_content(db, pid)
        db.execute('INSERT INTO events(id,project_id,kind,message,created_at) VALUES(?,?,?,?,?)',
                   (ident(), pid, 'assistant', f"采用{row['purpose']}生成草稿（{row['model_id']}），保留版本并等待人工审核", timestamp))
        db.execute('UPDATE assistant_drafts SET applied_at=?,apply_hash=?,updated_at=? WHERE id=?', (timestamp, apply_hash, timestamp, draft_id))
        return pid


def quick_project(body: QuickCreate):
    """An explicit content review, not a shortcut around human approval.

    The displayed single-shot brief IS its script, design and storyboard. No
    hidden AI output or template shots are approved by this transaction.
    """
    if not body.confirm_content:
        raise HTTPException(409, '请先复核并确认画面、主体/场景和单镜头内容')
    fingerprint = digest(body.model_dump(exclude={'request_id'}))
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT * FROM quick_project_requests WHERE request_id=?', (body.request_id,)).fetchone()
        if existing:
            if existing['request_hash'] != fingerprint:
                raise HTTPException(409, '此操作标识已用于另一份画面内容')
            return existing['project_id']
        pid, shot_id, script_id, scene_id, design_id, shot_version_id = (ident() for _ in range(6))
        timestamp = now()
        script = body.concept
        db.execute('''INSERT INTO projects(id,title,concept,genre,visual_style,aspect_ratio,status,script,created_at,updated_at,revision)
           VALUES(?,?,?,?,?,?,'ready_for_generation',?,?,?,1)''',
           (pid, body.title, body.concept, '单镜头创作', body.visual_style, body.aspect_ratio, script, timestamp, timestamp))
        db.execute('INSERT INTO script_versions VALUES(?,?,1,1,?,?,?,NULL,?)', (script_id, pid, script, 'human', 'approved', timestamp))
        scene = {'name': '本次画面主体与场景', 'description': body.concept, 'visual_style': body.visual_style}
        db.execute('INSERT INTO scene_versions VALUES(?,?,1,1,?,?,?,?)', (scene_id, pid, scene['name'], json.dumps(scene, ensure_ascii=False), 'human', timestamp))
        db.execute('INSERT INTO design_versions VALUES(?,?,1,1,?,?,?,?)', (design_id, pid, '[]', json.dumps([scene_id]), 'human', timestamp))
        shot = {'id': shot_id, 'project_id': pid, 'sort_order': 1, 'title': body.title,
                'description': body.concept, 'prompt': body.concept, 'camera': '按画面描述',
                'duration_sec': body.duration_sec, 'status': 'approved', 'created_at': timestamp}
        db.execute('INSERT INTO shots VALUES(:id,:project_id,:sort_order,:title,:description,:prompt,:camera,:duration_sec,:status,:created_at)', shot)
        db.execute('INSERT INTO shot_versions VALUES(?,?,1,1,?,?,?,?)', (shot_version_id, pid, shot_id, json.dumps(shot, ensure_ascii=False), 'human', timestamp))
        for target, version_id in [('script', script_id), ('design', design_id), ('storyboard', shot_version_id)]:
            db.execute('INSERT INTO approvals VALUES(?,?,NULL,?,?,?,?,?)',
                       (ident(), pid, target, version_id, 'approved', '用户明确复核单镜头画面、主体/场景、时长和画幅后确认；不包含后续付费生成授权', timestamp))
        db.execute('INSERT INTO events VALUES(?,?,?,?,?)', (ident(), pid, 'approved', '单镜头内容已人工确认，下一步选择素材、获取视频报价；尚未提交生成', timestamp))
        db.execute('INSERT INTO quick_project_requests VALUES(?,?,?)', (body.request_id, fingerprint, pid))
        return pid
