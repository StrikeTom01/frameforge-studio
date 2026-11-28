from __future__ import annotations

import hashlib
import os
import sqlite3
from typing import Any

from ..p2.repository import connect, ident, json_dump, json_load, now


def init_schema() -> None:
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS generation_tasks (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          shot_version_id TEXT, kind TEXT NOT NULL, mode TEXT NOT NULL, provider TEXT NOT NULL,
          idempotency_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL, estimated_cost_usd REAL NOT NULL DEFAULT 0,
          provider_job_id TEXT, request_id TEXT, parameters_json TEXT NOT NULL DEFAULT '{}',
          result_json TEXT NOT NULL DEFAULT '{}',
          error_json TEXT NOT NULL DEFAULT '[]', attempt INTEGER NOT NULL DEFAULT 0,
          max_attempts INTEGER NOT NULL DEFAULT 3, lease_until TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS usage_ledger (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          task_id TEXT NOT NULL REFERENCES generation_tasks(id) ON DELETE CASCADE,
          provider TEXT NOT NULL, estimated_cost_usd REAL NOT NULL DEFAULT 0,
          actual_cost_usd REAL, status TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_generation_tasks_project ON generation_tasks(project_id, created_at);
        CREATE INDEX IF NOT EXISTS ix_usage_ledger_project ON usage_ledger(project_id, created_at);
        ''')
        for column, definition in (
            ('result_json', "TEXT NOT NULL DEFAULT '{}'"),
            ('attempt', 'INTEGER NOT NULL DEFAULT 0'),
            ('max_attempts', 'INTEGER NOT NULL DEFAULT 3'),
            ('lease_until', 'TEXT'),
            # Existing attempted orders cannot be assumed never submitted.
            ('submission_phase', "TEXT NOT NULL DEFAULT 'legacy'"),
        ):
            exists = db.execute('PRAGMA table_info(generation_tasks)').fetchall()
            if not any(row['name'] == column for row in exists):
                db.execute(f'ALTER TABLE generation_tasks ADD COLUMN {column} {definition}')

    from ..image_generation.repository import init_schema as init_image_schema
    init_image_schema()


def stable_key(project_id: str, kind: str, shot_version_id: str | None, mode: str, parameters: dict[str, Any]) -> str:
    raw = json_dump({'project_id': project_id, 'kind': kind, 'shot_version_id': shot_version_id, 'mode': mode, 'parameters': parameters})
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def submission_uncertain(row) -> bool:
    item = dict(row)
    if item['mode'] != 'real' or item.get('provider_job_id'):
        return False
    phase = item.get('submission_phase', 'legacy')
    return phase != 'not_started' and not (phase == 'legacy' and item['attempt'] == 0)


def image_not_dispatched(row) -> bool:
    """Positive durable proof only; legacy/unknown phases never qualify."""
    item = dict(row)
    return (item['kind'] == 'image' and item['mode'] == 'real'
            and not item.get('provider_job_id') and item.get('submission_phase') == 'not_started')


def task_payload(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    parameters = json_load(result.pop('parameters_json'), {})
    result['parameters'] = {k: v for k, v in parameters.items() if not k.startswith('_')}
    result['result'] = json_load(result.pop('result_json'), {})
    result['errors'] = json_load(result.pop('error_json'), [])
    delivery_error = (result['errors'] or [{}])[-1].get('code') in {
        'UNSAFE_ARTIFACT_URL', 'DOWNLOAD_DNS_ERROR', 'DOWNLOAD_FAILED', 'INVALID_VIDEO', 'ARTIFACT_TOO_LARGE', 'ARTIFACT_INVALID', 'IMAGE_RESULT_MISSING'}
    result['can_retry'] = result['attempt'] < result['max_attempts'] and (
        result['status'] == 'retryable_failed' or (result['status'] == 'failed' and (
            result['mode'] != 'real' or image_not_dispatched(row) or (bool(result['provider_job_id']) and delivery_error))))
    if submission_uncertain(row):
        result['can_retry'] = False
    if result['can_retry']:
        if result['kind'] == 'image' and result['mode'] == 'real':
            from ..image_generation.policy import retry_allowed
            result['can_retry'] = retry_allowed(row, parameters)
        else:
            with connect() as db:
                project = db.execute('SELECT status,revision FROM projects WHERE id=?', (result['project_id'],)).fetchone()
            result['can_retry'] = bool(project and project['status'] == 'ready_for_generation'
                                       and parameters.get('project_revision', project['revision']) == project['revision'])
        if result['mode'] == 'real':
            from .connection import credential_id
            result['can_retry'] = result['can_retry'] and parameters.get('_credential_id') == credential_id()
    if result['kind'] == 'image' and result['mode'] == 'real':
        result['client_request_id'] = parameters.get('_client_request_id')
        result['parameters'].pop('project_revision', None)
        result['result'].setdefault('outputs', [])
        result['result'].setdefault('actual_cost_rmb', None)
        if result['status'] == 'failed':
            for output in result['result']['outputs']:
                if output.get('state') != 'available':
                    output['state'] = 'failed'
                    last = (result['errors'] or [{}])[-1]
                    output['error'] = {'code': last.get('code', 'IMAGE_FAILED'), 'message': last.get('message', '图片任务失败')}
    return result
