from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path(os.environ.get('FRAMEFORGE_DATA', str(ROOT / 'data')))
DB_PATH = DATA_DIR / 'studio.sqlite3'


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def ident() -> str:
    return str(uuid.uuid4())


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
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


def row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row else None


def rows(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


def init_schema() -> None:
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS schema_migrations (
          version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS script_versions (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          version INTEGER NOT NULL, project_revision INTEGER NOT NULL, content TEXT NOT NULL,
          source_mode TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft', parent_id TEXT,
          created_at TEXT NOT NULL, UNIQUE(project_id, version)
        );
        CREATE TABLE IF NOT EXISTS character_versions (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          version INTEGER NOT NULL, project_revision INTEGER NOT NULL, name TEXT NOT NULL,
          data_json TEXT NOT NULL, source_mode TEXT NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(project_id, version, name)
        );
        CREATE TABLE IF NOT EXISTS scene_versions (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          version INTEGER NOT NULL, project_revision INTEGER NOT NULL, name TEXT NOT NULL,
          data_json TEXT NOT NULL, source_mode TEXT NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(project_id, version, name)
        );
        CREATE TABLE IF NOT EXISTS design_versions (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          version INTEGER NOT NULL, project_revision INTEGER NOT NULL,
          character_version_ids_json TEXT NOT NULL, scene_version_ids_json TEXT NOT NULL,
          source_mode TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(project_id, version)
        );
        CREATE TABLE IF NOT EXISTS shot_versions (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          version INTEGER NOT NULL, project_revision INTEGER NOT NULL, shot_id TEXT,
          data_json TEXT NOT NULL, source_mode TEXT NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(project_id, version, shot_id)
        );
        CREATE TABLE IF NOT EXISTS approvals (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          run_id TEXT, target_type TEXT NOT NULL, target_version_id TEXT NOT NULL,
          decision TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
          UNIQUE(run_id, target_version_id, decision)
        );
        CREATE TABLE IF NOT EXISTS workflow_runs (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          thread_id TEXT NOT NULL, input_revision INTEGER NOT NULL, mode TEXT NOT NULL,
          status TEXT NOT NULL, current_node TEXT NOT NULL, state_json TEXT NOT NULL,
          error_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS workflow_checkpoints (
          id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
          node TEXT NOT NULL, state_json TEXT NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(run_id, node)
        );
        CREATE TABLE IF NOT EXISTS workflow_traces (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL, run_id TEXT NOT NULL,
          node TEXT NOT NULL, input_revision INTEGER NOT NULL, provider_mode TEXT NOT NULL,
          status TEXT NOT NULL, duration_ms INTEGER NOT NULL DEFAULT 0, error_code TEXT,
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_script_versions_project ON script_versions(project_id, version);
        CREATE INDEX IF NOT EXISTS ix_approvals_project ON approvals(project_id, created_at);
        CREATE INDEX IF NOT EXISTS ix_workflow_runs_project ON workflow_runs(project_id, updated_at);
        ''')
        if 'execution_token' not in {row['name'] for row in db.execute('PRAGMA table_info(workflow_runs)')}:
            db.execute("ALTER TABLE workflow_runs ADD COLUMN execution_token TEXT NOT NULL DEFAULT ''")
        db.execute('INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES(?, ?)', (1, now()))


def ensure_legacy_snapshot(db: sqlite3.Connection, project_id: str) -> None:
    project = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
    if project is None:
        raise KeyError('项目不存在')
    script_count = db.execute('SELECT COUNT(*) FROM script_versions WHERE project_id=?', (project_id,)).fetchone()[0]
    if project['script'] and script_count == 0:
        db.execute('''INSERT INTO script_versions(id,project_id,version,project_revision,content,source_mode,status,parent_id,created_at)
                      VALUES(?,?,?,?,?,?,?,?,?)''', (ident(), project_id, 1, project['revision'], project['script'], 'human', 'legacy', None, now()))
    shot_count = db.execute('SELECT COUNT(*) FROM shot_versions WHERE project_id=?', (project_id,)).fetchone()[0]
    if shot_count == 0:
        shots = db.execute('SELECT * FROM shots WHERE project_id=? ORDER BY sort_order', (project_id,)).fetchall()
        for index, shot in enumerate(shots, 1):
            db.execute('''INSERT INTO shot_versions(id,project_id,version,project_revision,shot_id,data_json,source_mode,created_at)
                          VALUES(?,?,?,?,?,?,?,?)''', (ident(), project_id, 1, project['revision'], shot['id'], json.dumps(dict(shot), ensure_ascii=False), 'human', now()))


def latest_version(db: sqlite3.Connection, table: str, project_id: str) -> int:
    if table not in {'script_versions', 'character_versions', 'scene_versions', 'design_versions', 'shot_versions'}:
        raise ValueError('invalid version table')
    return int(db.execute(f'SELECT COALESCE(MAX(version), 0) FROM {table} WHERE project_id=?', (project_id,)).fetchone()[0])


def json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def json_load(value: str, fallback: Any) -> Any:
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback
