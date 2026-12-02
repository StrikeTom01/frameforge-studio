import json
from fastapi import APIRouter, HTTPException, Depends, Request
from fastapi.responses import FileResponse
from ..p3.connection import require_local
from . import repository as repo, service
from .domain import Timeline, ExportRequest, RetryRequest, AdoptionTimeline

def local_access(request: Request):
    require_local(request)


router = APIRouter(prefix='/projects/{project_id}/exports', tags=['local-exports'], dependencies=[Depends(local_access)])


def adopted_state(db, project_id):
    repo.project(db, project_id)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='production_adoptions'").fetchone():
        return {'available': False, 'ready': False, 'shots': [], 'blockers': ['逐镜采用模块尚未挂载']}
    from ..production.application import project_state
    state = project_state(db, project_id)
    blockers = []
    for index, shot in enumerate(state['shots']):
        adoption = shot['adoption']
        if not adoption or not adoption['valid']:
            reasons = adoption['invalid_reasons'] if adoption else ['尚未明确采用视频']
            blockers.append(f'镜头 {index + 1}: ' + '；'.join(reasons))
    if not state['shots']:
        blockers.append('项目暂无镜头')
    return {'available': True, 'ready': not blockers, 'shots': state['shots'], 'blockers': blockers}


@router.get('/adopted')
def adopted(project_id: str):
    with repo.connect() as db:
        state = adopted_state(db, project_id)
        return {k: v for k, v in state.items() if k != 'shots'} | {'shot_count': len(state['shots'])}


def persist_version(db, project_id, expected, document, sources):
    db.execute('INSERT OR IGNORE INTO export_heads(project_id,version) VALUES(?,0)', (project_id,))
    changed = db.execute('UPDATE export_heads SET version=version+1 WHERE project_id=? AND version=?', (project_id, expected))
    if changed.rowcount != 1:
        raise HTTPException(409, '时间线版本冲突，请重新加载最新版本后保存')
    version = expected + 1
    db.execute('INSERT INTO export_versions VALUES(?,?,?,?,?)', (project_id, version, json.dumps(document), json.dumps(sources), repo.now()))
    return repo.version_payload(db.execute('SELECT * FROM export_versions WHERE project_id=? AND version=?', (project_id, version)).fetchone())


@router.post('/versions/from-adoptions', status_code=201)
def from_adoptions(project_id: str, body: AdoptionTimeline):
    with repo.connect() as db:
        # Admission locks the adoption validity projection and the timeline CAS together.
        db.execute('BEGIN IMMEDIATE')
        state = adopted_state(db, project_id)
        if not state['ready']:
            raise HTTPException(409, '；'.join(state['blockers']))
        clips, provenance = [], []
        try:
            for shot in state['shots']:
                item = shot['adoption']
                meta, _ = service.resolve_source(db, project_id, item['asset_id'])
                clips.append({'asset_id': item['asset_id'], 'in_sec': 0, 'out_sec': meta['duration']})
                provenance.append({k: item[k] for k in ('id', 'shot_id', 'shot_version_id', 'project_revision', 'task_id', 'asset_id')})
            timeline = Timeline(expected_version=body.expected_version, clips=clips, aspect_ratio=body.aspect_ratio)
            document, sources = service.snapshot(db, project_id, timeline)
        except (ValueError, OSError) as exc:
            raise HTTPException(422, str(exc).replace(str(repo.DATA_DIR), '<local-data>')) from exc
        document['adoptions'] = provenance
        return persist_version(db, project_id, body.expected_version, document, sources)


@router.get('/sources')
def sources(project_id: str):
    items = []
    with repo.connect() as db:
        repo.project(db, project_id)
        assets = db.execute("SELECT * FROM assets WHERE project_id=? AND (media_type LIKE 'video/%' OR media_type LIKE 'audio/%') ORDER BY created_at,id", (project_id,)).fetchall()
        tasks = db.execute("SELECT id,result_json FROM generation_tasks WHERE project_id=? AND kind='video' AND status IN ('completed','succeeded')", (project_id,)).fetchall()
        for asset in assets:
            item = {'asset_id': asset['id'], 'filename': asset['filename'], 'kind': asset['media_type'].split('/')[0],
                    'task_ids': [t['id'] for t in tasks if json.loads(t['result_json']).get('artifact_url') == asset['url']]}
            try:
                meta, _ = service.resolve_source(db, project_id, asset['id'], kind=item['kind'])
                item.update({k: v for k, v in meta.items() if k not in ('sha256', 'size_bytes')})
                item['available'] = True
            except (ValueError, OSError) as exc:
                item.update(available=False, error=str(exc).replace(str(repo.DATA_DIR), '<local-data>'))
            items.append(item)
    return {'sources': items}


@router.get('/versions')
def versions(project_id: str):
    with repo.connect() as db:
        repo.project(db, project_id)
        items = db.execute('SELECT * FROM export_versions WHERE project_id=? ORDER BY version DESC', (project_id,)).fetchall()
    return {'head_version': items[0]['version'] if items else 0, 'versions': [repo.version_payload(r) for r in items]}


@router.post('/versions', status_code=201)
def save(project_id: str, body: Timeline):
    with repo.connect() as db:
        repo.project(db, project_id)
        try:
            document, sources = service.snapshot(db, project_id, body)
        except (ValueError, OSError) as exc:
            raise HTTPException(422, str(exc).replace(str(repo.DATA_DIR), '<local-data>')) from exc
        db.execute('BEGIN IMMEDIATE')
        return persist_version(db, project_id, body.expected_version, document, sources)


@router.get('/jobs')
def jobs(project_id: str):
    with repo.connect() as db:
        repo.project(db, project_id)
        return {'jobs': [repo.job_payload(row) for row in db.execute('SELECT * FROM export_jobs WHERE project_id=? ORDER BY created_at DESC,rowid DESC', (project_id,))]}


@router.post('/jobs', status_code=202)
def create_job(project_id: str, body: ExportRequest):
    with repo.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        repo.project(db, project_id)
        existing = db.execute('SELECT * FROM export_jobs WHERE project_id=? AND request_id=?', (project_id, body.request_id)).fetchone()
        if existing:
            if existing['version'] != body.version:
                raise HTTPException(409, '同一请求编号不能用于不同版本')
            payload = repo.job_payload(existing)
        else:
            if not db.execute('SELECT 1 FROM export_versions WHERE project_id=? AND version=?', (project_id, body.version)).fetchone():
                raise HTTPException(404, '时间线版本不存在')
            jid, timestamp = repo.ident(), repo.now()
            db.execute("INSERT INTO export_jobs(id,project_id,version,request_id,status,created_at,updated_at) VALUES(?,?,?,?,'queued',?,?)", (jid, project_id, body.version, body.request_id, timestamp, timestamp))
            db.execute("INSERT INTO export_attempts VALUES(?,1,'queued',NULL,?,?)", (jid, timestamp, timestamp))
            payload = repo.job_payload(repo.get_job(db, project_id, jid))
    if payload['status'] == 'queued':
        service.schedule(payload['id'])
    return payload


@router.get('/jobs/{job_id}')
def job(project_id: str, job_id: str):
    with repo.connect() as db:
        return repo.job_payload(repo.get_job(db, project_id, job_id))


@router.post('/jobs/{job_id}/retry')
def retry(project_id: str, job_id: str, body: RetryRequest):
    with repo.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = repo.get_job(db, project_id, job_id)
        if row['attempt'] > body.expected_attempt:
            payload = repo.job_payload(row)  # Retransmission of an already accepted retry.
        else:
            if row['attempt'] != body.expected_attempt or row['status'] not in ('failed', 'interrupted') or row['attempt'] >= service.MAX_ATTEMPTS:
                raise HTTPException(409, '当前任务不可重试；最多尝试3次')
            timestamp = repo.now()
            db.execute("UPDATE export_jobs SET status='queued',attempt=attempt+1,progress=0,error=NULL,token=NULL,updated_at=? WHERE id=?", (timestamp, job_id))
            db.execute("INSERT INTO export_attempts VALUES(?,?,'queued',NULL,?,?)", (job_id, row['attempt'] + 1, timestamp, timestamp))
            payload = repo.job_payload(repo.get_job(db, project_id, job_id))
    if payload['status'] == 'queued':
        service.schedule(job_id)
    return payload


@router.get('/jobs/{job_id}/download')
def download(project_id: str, job_id: str):
    with repo.connect() as db:
        row = repo.get_job(db, project_id, job_id)
        if row['status'] != 'succeeded':
            raise HTTPException(409, '导出尚未成功')
        path = repo.output_path(job_id, row['attempt'])
        if not path.is_file():
            raise HTTPException(410, '导出文件缺失，请重新导出此版本')
        return FileResponse(path, media_type='video/mp4', filename=f'export-v{row["version"]}.mp4')
