from ..p2.repository import connect


def init_schema():
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS image_quotes (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
          snapshot_json TEXT NOT NULL, input_digest TEXT NOT NULL, credential_id TEXT NOT NULL,
          price_json TEXT NOT NULL, expires_at TEXT NOT NULL, consumed_task_id TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS image_commands (
          project_id TEXT NOT NULL REFERENCES projects(id), request_id TEXT NOT NULL,
          request_digest TEXT NOT NULL, task_id TEXT NOT NULL REFERENCES generation_tasks(id),
          PRIMARY KEY(project_id,request_id));
        CREATE TABLE IF NOT EXISTS image_outputs (
          id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES generation_tasks(id),
          ordinal INTEGER NOT NULL, asset_id TEXT NOT NULL REFERENCES assets(id),
          payload_json TEXT NOT NULL, UNIQUE(task_id,ordinal));
        CREATE TABLE IF NOT EXISTS image_transfers (
          cache_key TEXT PRIMARY KEY, url TEXT NOT NULL, created_at TEXT NOT NULL);
        ''')
        cols = {r['name'] for r in db.execute('PRAGMA table_info(usage_ledger)')}
        for col in ('estimated_cost_rmb', 'actual_cost_rmb'):
            if col not in cols: db.execute(f'ALTER TABLE usage_ledger ADD COLUMN {col} REAL')
