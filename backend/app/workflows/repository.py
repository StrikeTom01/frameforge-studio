import json
from fastapi import HTTPException
from ..p2.repository import connect, now
from .domain import LayoutUpdate, NODE_TYPES, template

def init_schema():
    from .definition_repository import init_schema as init_definition_schema
    init_definition_schema()
    from .execution_repository import init_schema as init_execution_schema
    init_execution_schema()
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS canvas_documents (
          project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
          schema_version INTEGER NOT NULL, definition_revision INTEGER NOT NULL,
          layout_revision INTEGER NOT NULL, document_json TEXT NOT NULL, updated_at TEXT NOT NULL)''')

def _read(db,project_id):
    if not db.execute('SELECT 1 FROM projects WHERE id=?',(project_id,)).fetchone():
        raise HTTPException(404,'项目不存在')
    row=db.execute('SELECT document_json FROM canvas_documents WHERE project_id=?',(project_id,)).fetchone()
    return json.loads(row['document_json']) if row else template(project_id)

def read(project_id):
    with connect() as db:return _read(db,project_id)

def save_layout(project_id,body:LayoutUpdate):
    if set(body.positions)-NODE_TYPES.keys():raise HTTPException(422,'布局包含未知制作节点')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        doc=_read(db,project_id)
        if body.expected_revision!=doc['layout_revision']:
            raise HTTPException(409,'布局已在其他窗口更新，请重新载入后再保存')
        for node in doc['nodes']:
            if node['id'] in body.positions:node['position']=body.positions[node['id']].model_dump()
        if body.viewport is not None:doc['viewport']=body.viewport.model_dump()
        doc['layout_revision']+=1
        db.execute('''INSERT INTO canvas_documents VALUES(?,?,?,?,?,?)
          ON CONFLICT(project_id) DO UPDATE SET layout_revision=excluded.layout_revision,
          document_json=excluded.document_json,updated_at=excluded.updated_at''',
          (project_id,1,doc['definition_revision'],doc['layout_revision'],json.dumps(doc,ensure_ascii=False),now()))
        return doc
