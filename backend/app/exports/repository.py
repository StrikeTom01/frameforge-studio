"""Additive SQLite state; immutable versions and CAS-protected export attempts."""
import json
import re
from fastapi import HTTPException
from ..p2.repository import connect, ident, now, DATA_DIR


def init_schema():
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS export_heads (
          project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
          version INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS export_versions (
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          version INTEGER NOT NULL, document_json TEXT NOT NULL, sources_json TEXT NOT NULL,
          created_at TEXT NOT NULL, PRIMARY KEY(project_id,version));
        CREATE TABLE IF NOT EXISTS export_jobs (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          version INTEGER NOT NULL, request_id TEXT NOT NULL, status TEXT NOT NULL,
          progress INTEGER NOT NULL DEFAULT 0, attempt INTEGER NOT NULL DEFAULT 1,
          token TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          UNIQUE(project_id,request_id),
          FOREIGN KEY(project_id,version) REFERENCES export_versions(project_id,version));
        CREATE TABLE IF NOT EXISTS export_attempts (
          job_id TEXT NOT NULL REFERENCES export_jobs(id) ON DELETE CASCADE,
          attempt INTEGER NOT NULL, status TEXT NOT NULL, error TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(job_id,attempt));
        CREATE TRIGGER IF NOT EXISTS export_versions_immutable BEFORE UPDATE ON export_versions
          BEGIN SELECT RAISE(ABORT,'Export versions are immutable'); END;
        CREATE INDEX IF NOT EXISTS ix_export_jobs_project ON export_jobs(project_id,created_at);
        ''')


def project(db, pid):
    if not db.execute('SELECT 1 FROM projects WHERE id=?', (pid,)).fetchone():
        raise HTTPException(404, '项目不存在')


def version_payload(row):
    document = json.loads(row['document_json'])
    return {'version': row['version'], 'created_at': row['created_at'], **document,
            'source_mode': 'adoption_snapshot' if document.get('adoptions') else 'manual_selection',
            'current_adoption_status': 'not_asserted'}


def job_payload(row):
    result = dict(row)
    result.pop('token', None)
    result['can_retry'] = result['status'] in ('failed', 'interrupted') and result['attempt'] < 3
    result['download_url'] = f'/api/projects/{result["project_id"]}/exports/jobs/{result["id"]}/download' if result['status'] == 'succeeded' else None
    return result


def get_job(db, pid, jid):
    project(db, pid)
    row = db.execute('SELECT * FROM export_jobs WHERE id=? AND project_id=?', (jid, pid)).fetchone()
    if not row:
        raise HTTPException(404, '导出任务不存在')
    return row


def output_path(jid, attempt):
    if not re.fullmatch(r'[a-f0-9-]{36}', jid) or not isinstance(attempt, int) or attempt < 1:
        raise ValueError('Invalid export identity')
    root = (DATA_DIR / 'exports').resolve()
    path = root / jid / f'attempt-{attempt}' / 'output.mp4'
    if not path.resolve().is_relative_to(root):
        raise ValueError('Unsafe export path')
    return path
