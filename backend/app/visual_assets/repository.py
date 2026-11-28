"""Additive visual tables. Existing asset bytes and legacy approvals stay in place."""
from ..p2.repository import connect, ident, now, DATA_DIR


def init_schema():
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS visual_entities (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          kind TEXT NOT NULL CHECK(kind IN ('character','scene','style')), name TEXT NOT NULL,
          latest_version INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS visual_variants (
          id TEXT PRIMARY KEY, entity_id TEXT NOT NULL REFERENCES visual_entities(id) ON DELETE CASCADE,
          variant_key TEXT NOT NULL, UNIQUE(entity_id,variant_key));
        CREATE TABLE IF NOT EXISTS visual_images (
          asset_id TEXT PRIMARY KEY REFERENCES assets(id) ON DELETE CASCADE,
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          sha256 TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
          media_type TEXT NOT NULL, byte_size INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS visual_image_roles (
          asset_id TEXT PRIMARY KEY REFERENCES assets(id) ON DELETE CASCADE, role TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS visual_image_claims (
          asset_id TEXT PRIMARY KEY REFERENCES assets(id) ON DELETE CASCADE,
          entity_id TEXT NOT NULL REFERENCES visual_entities(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS visual_versions (
          id TEXT PRIMARY KEY, entity_id TEXT NOT NULL REFERENCES visual_entities(id) ON DELETE CASCADE,
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          version INTEGER NOT NULL, variant_id TEXT NOT NULL REFERENCES visual_variants(id),
          manifest_json TEXT NOT NULL, digest TEXT NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(entity_id,version));
        CREATE TABLE IF NOT EXISTS visual_bindings (
          id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          shot_id TEXT NOT NULL, version INTEGER NOT NULL, project_revision INTEGER NOT NULL,
          manifest_json TEXT NOT NULL, digest TEXT NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(project_id,shot_id,version));
        CREATE TABLE IF NOT EXISTS visual_command_receipts (
          request_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          request_digest TEXT NOT NULL, response_json TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS ix_visual_entities_project ON visual_entities(project_id);
        CREATE INDEX IF NOT EXISTS ix_visual_bindings_shot ON visual_bindings(project_id,shot_id,version);
        CREATE TRIGGER IF NOT EXISTS visual_versions_immutable BEFORE UPDATE ON visual_versions
          BEGIN SELECT RAISE(ABORT, 'Visual versions are immutable'); END;
        CREATE TRIGGER IF NOT EXISTS visual_bindings_immutable BEFORE UPDATE ON visual_bindings
          BEGIN SELECT RAISE(ABORT, 'Visual binding history is immutable'); END;
        ''')
