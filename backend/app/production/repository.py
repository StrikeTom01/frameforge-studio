from ..p2.repository import connect


def init_schema():
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS production_adoptions (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          shot_id TEXT NOT NULL, shot_version_id TEXT NOT NULL, project_revision INTEGER NOT NULL,
          task_id TEXT NOT NULL, asset_id TEXT NOT NULL, asset_sha256 TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_production_shot ON production_adoptions(project_id,shot_id);
        ''')
