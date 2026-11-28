"""Additive, project-scoped workspace preferences."""
import json
from typing import Literal
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from .p2.repository import connect, now, ident, latest_version

router = APIRouter()

class GenerationSettings(BaseModel):
    duration_sec: int = Field(default=5, ge=1, le=8)
    resolution: Literal['360P', '480P', '720P'] = '360P'

def init_schema():
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS project_generation_settings (
          project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
          settings_json TEXT NOT NULL, updated_at TEXT NOT NULL)''')

def read_settings(db, project_id):
    row = db.execute('SELECT settings_json FROM project_generation_settings WHERE project_id=?', (project_id,)).fetchone()
    return GenerationSettings(**json.loads(row['settings_json'])).model_dump() if row else GenerationSettings().model_dump()

def write_settings(db, project_id, settings):
    db.execute('''INSERT INTO project_generation_settings VALUES(?,?,?)
      ON CONFLICT(project_id) DO UPDATE SET settings_json=excluded.settings_json,updated_at=excluded.updated_at''',
      (project_id, settings.model_dump_json(), now()))

def snapshot_manual_content(db, project_id, approved_target=None):
    """Preserve manual edits and bind compatibility approvals to immutable content."""
    project = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
    targets = {}
    if project['script']:
        existing = db.execute('SELECT id FROM script_versions WHERE project_id=? AND project_revision=? AND content=? ORDER BY version DESC LIMIT 1',
                              (project_id, project['revision'], project['script'])).fetchone()
        script_id = existing['id'] if existing else ident()
        if not existing:
            db.execute('INSERT INTO script_versions VALUES(?,?,?,?,?,?,?,?,?)', (script_id, project_id, latest_version(db, 'script_versions', project_id) + 1, project['revision'], project['script'], 'human', 'snapshot', None, now()))
        targets['script'] = script_id
    shots = db.execute('SELECT * FROM shots WHERE project_id=? ORDER BY sort_order,created_at', (project_id,)).fetchall()
    if shots:
        version = latest_version(db, 'shot_versions', project_id) + 1
        for shot in shots:
            data = json.dumps(dict(shot), ensure_ascii=False)
            existing = db.execute('SELECT id FROM shot_versions WHERE project_id=? AND project_revision=? AND shot_id=? AND data_json=? ORDER BY version DESC LIMIT 1', (project_id, project['revision'], shot['id'], data)).fetchone()
            shot_version_id = existing['id'] if existing else ident()
            if not existing:
                db.execute('INSERT INTO shot_versions VALUES(?,?,?,?,?,?,?,?)', (shot_version_id, project_id, version, project['revision'], shot['id'], data, 'human', now()))
            targets.setdefault('storyboard', shot_version_id)
    if approved_target and approved_target in targets:
        db.execute('INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?)', (ident(), project_id, None, approved_target, targets[approved_target], 'approved', '人工编辑流程确认', now()))

def repair_workflow_projections():
    """Restore only missing projections from the latest matching-revision run."""
    repaired = 0
    with connect() as db:
        for project in db.execute('SELECT * FROM projects').fetchall():
            row = db.execute('SELECT * FROM workflow_runs WHERE project_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1', (project['id'],)).fetchone()
            if not row or row['input_revision'] != project['revision']:
                continue
            state = json.loads(row['state_json'])
            changed = False
            content = state.get('script_text') or state.get('script_result', {}).get('content')
            if not project['script'] and content:
                db.execute('UPDATE projects SET script=? WHERE id=?', (content, project['id']))
                changed = True
            shots = state.get('storyboard_result', {}).get('shots', [])
            if shots and not db.execute('SELECT 1 FROM shots WHERE project_id=?', (project['id'],)).fetchone():
                for index, item in enumerate(shots):
                    db.execute('INSERT INTO shots VALUES(?,?,?,?,?,?,?,?,?,?)', (ident(), project['id'], index + 1, item['title'], item.get('description', ''), item.get('prompt', ''), item.get('camera', ''), item.get('duration_sec', 5), 'draft', now()))
                changed = True
            target = (state.get('pending_approval') or {}).get('target_type')
            stage = {'script': 'script_review', 'design': 'design_review', 'storyboard': 'storyboard_review'}.get(target)
            if project['status'] == 'draft' and stage and content:
                db.execute('UPDATE projects SET status=? WHERE id=?', (stage, project['id']))
                changed = True
            if changed:
                repaired += 1
    return repaired

@router.put('/projects/{project_id}/generation-settings')
def save_settings(project_id: str, body: GenerationSettings):
    with connect() as db:
        if not db.execute('SELECT 1 FROM projects WHERE id=?', (project_id,)).fetchone():
            raise HTTPException(404, '项目不存在')
        write_settings(db, project_id, body)
    return body.model_dump()
