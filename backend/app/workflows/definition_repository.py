"""Custom definitions: immutable history, separate layout CAS, project-scoped reads."""
from __future__ import annotations

import json

from fastapi import HTTPException

from ..p2.repository import connect, now
from .definition_domain import (
    DefinitionUpdate, GraphDefinition, LayoutUpdate, error, result, validate_graph,
)


def init_schema():
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS canvas_custom_documents (
          project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
          definition_revision INTEGER NOT NULL DEFAULT 0,
          layout_revision INTEGER NOT NULL DEFAULT 0,
          positions_json TEXT NOT NULL DEFAULT '{}', viewport_json TEXT,
          updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS workflow_definition_revisions (
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          canvas_id TEXT NOT NULL CHECK(canvas_id='custom'),
          revision INTEGER NOT NULL CHECK(revision>0), schema_version INTEGER NOT NULL CHECK(schema_version=1),
          definition_json TEXT NOT NULL, created_at TEXT NOT NULL,
          PRIMARY KEY(project_id,canvas_id,revision));
        CREATE TRIGGER IF NOT EXISTS workflow_definitions_immutable
          BEFORE UPDATE ON workflow_definition_revisions
          BEGIN SELECT RAISE(ABORT, 'Workflow definitions are immutable'); END;
        CREATE TRIGGER IF NOT EXISTS workflow_definitions_no_delete
          BEFORE DELETE ON workflow_definition_revisions
          WHEN EXISTS(SELECT 1 FROM projects WHERE id=OLD.project_id)
          BEGIN SELECT RAISE(ABORT, 'Workflow definition history cannot be deleted'); END;
        ''')


def require_project(db, project_id):
    row=db.execute('SELECT * FROM projects WHERE id=?',(project_id,)).fetchone()
    if row is None: raise HTTPException(404,'项目不存在')
    return row


def check_project(project_id):
    with connect() as db: require_project(db,project_id)


def _history(db, project_id, revision):
    row=db.execute('''SELECT * FROM workflow_definition_revisions
      WHERE project_id=? AND canvas_id='custom' AND revision=?''',(project_id,revision)).fetchone()
    if row is None: raise HTTPException(404,'画布定义版本不存在')
    return dict(id='custom', project_id=project_id, definition_revision=revision,
                created_at=row['created_at'], **json.loads(row['definition_json']))


def read_definition(project_id, revision):
    """Pinned immutable definition for C13 snapshots; never overlays current layout."""
    with connect() as db:
        require_project(db,project_id)
        return _history(db,project_id,revision)


def list_definitions(project_id):
    with connect() as db:
        require_project(db,project_id)
        return {'id':'custom','project_id':project_id,'revisions':[
            dict(row) for row in db.execute('''SELECT revision AS definition_revision,schema_version,created_at
              FROM workflow_definition_revisions WHERE project_id=? AND canvas_id='custom' ORDER BY revision DESC''',(project_id,))]}


def _read(db, project_id):
    require_project(db,project_id)
    row=db.execute('SELECT * FROM canvas_custom_documents WHERE project_id=?',(project_id,)).fetchone()
    doc=dict(id='custom',project_id=project_id,schema_version=1,definition_revision=0,
             layout_revision=0,nodes=[],edges=[],viewport=None)
    if row is None: return doc
    if row['definition_revision']:
        historical=_history(db,project_id,row['definition_revision'])
        doc.update(nodes=historical['nodes'],edges=historical['edges'])
    positions=json.loads(row['positions_json'])
    for node in doc['nodes']:
        if node['id'] in positions: node['position']=positions[node['id']]
    doc.update(definition_revision=row['definition_revision'],layout_revision=row['layout_revision'],
               viewport=json.loads(row['viewport_json']) if row['viewport_json'] else None)
    return doc


def read(project_id):
    with connect() as db: return _read(db,project_id)


def _validate(db, project_id, graph, *, targets=None, complete=True):
    project=require_project(db,project_id)
    report=validate_graph(graph,targets=targets,complete=complete)
    errors=report['errors']
    for node in graph.nodes:
        key={'character':'version_id','scene':'version_id','style':'version_id',
             'shot':'shot_id','image_asset':'asset_id'}.get(node.type)
        ref=node.config.get(key) if key else None
        if ref and isinstance(ref,str):
            if key=='version_id':
                row=db.execute('''SELECT 1 FROM visual_versions v JOIN visual_entities e ON v.entity_id=e.id
                  WHERE v.id=? AND v.project_id=? AND e.project_id=? AND e.kind=?''',
                  (ref,project_id,project_id,node.type)).fetchone()
            elif key=='shot_id':
                row=db.execute('SELECT 1 FROM shots WHERE id=? AND project_id=?',(ref,project_id)).fetchone()
            else:
                row=db.execute("SELECT 1 FROM assets WHERE id=? AND project_id=? AND media_type LIKE 'image/%'",(ref,project_id)).fetchone()
            if row is None:
                # Same error for absent/foreign refs: never disclose another project's records.
                errors.append(error('INVALID_REFERENCE','引用不存在、类型不符或不属于本项目: '+key,node.id))
        if complete:
            missing=(node.type=='brief' and not project['concept'].strip()) or (
                node.type=='script' and not project['script'].strip()) or (
                node.type=='storyboard' and not db.execute('SELECT 1 FROM shots WHERE project_id=? LIMIT 1',(project_id,)).fetchone())
            if missing:
                errors.append(error('MISSING_CONTENT','项目尚未保存该节点需要的内容',node.id,blocking='execution'))
    return result(errors,report['topological_order'],report['target_closure'])


def validate(project_id, graph: GraphDefinition, targets=None):
    with connect() as db:
        # One read transaction: references and project content share a consistent view.
        db.execute('BEGIN')
        return _validate(db,project_id,graph,targets=targets)


def _conflict(revision, kind):
    raise HTTPException(409,dict(code='REVISION_CONFLICT',revision_kind=kind,current_revision=revision,
                                message='画布已在其他窗口更新，请重新载入后再保存'))


def save_definition(project_id, body: DefinitionUpdate):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current=_read(db,project_id)
        if body.expected_revision!=current['definition_revision']:
            _conflict(current['definition_revision'],'definition')
        report=_validate(db,project_id,body,complete=False)
        if not report['structural_valid']: raise HTTPException(422,report)
        revision=current['definition_revision']+1
        graph=body.model_dump(exclude={'expected_revision'})
        positions={n['id']:n['position'] for n in current['nodes']}
        for n in graph['nodes']:
            # Existing positions always come from committed layout, never stale PUT data.
            if n['id'] not in positions: positions[n['id']]=n['position']
            n['position']=positions[n['id']]
        positions={n['id']:positions[n['id']] for n in graph['nodes']}
        stamp=now()
        db.execute('INSERT INTO workflow_definition_revisions VALUES(?,?,?,?,?,?)',
                   (project_id,'custom',revision,1,json.dumps(graph,ensure_ascii=False,allow_nan=False),stamp))
        db.execute('''INSERT INTO canvas_custom_documents(project_id,definition_revision,positions_json,updated_at)
          VALUES(?,?,?,?) ON CONFLICT(project_id) DO UPDATE SET
          definition_revision=excluded.definition_revision,positions_json=excluded.positions_json,updated_at=excluded.updated_at''',
          (project_id,revision,json.dumps(positions,allow_nan=False),stamp))
        return _read(db,project_id)


def save_layout(project_id, body: LayoutUpdate):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current=_read(db,project_id)
        if body.expected_revision!=current['layout_revision']:
            _conflict(current['layout_revision'],'layout')
        positions={n['id']:n['position'] for n in current['nodes']}
        unknown=set(body.positions)-set(positions)
        if unknown:
            raise HTTPException(422,result([error('UNKNOWN_NODE','布局引用不存在的节点',key) for key in sorted(unknown)]))
        positions.update({key:value.model_dump() for key,value in body.positions.items()})
        viewport=current['viewport']
        if 'viewport' in body.model_fields_set:
            viewport=body.viewport.model_dump() if body.viewport is not None else None
        db.execute('''INSERT INTO canvas_custom_documents(project_id,layout_revision,positions_json,viewport_json,updated_at)
          VALUES(?,?,?,?,?) ON CONFLICT(project_id) DO UPDATE SET
          layout_revision=excluded.layout_revision,positions_json=excluded.positions_json,
          viewport_json=excluded.viewport_json,updated_at=excluded.updated_at''',
          (project_id,current['layout_revision']+1,json.dumps(positions,allow_nan=False),
           json.dumps(viewport,allow_nan=False) if viewport is not None else None,now()))
        return _read(db,project_id)
