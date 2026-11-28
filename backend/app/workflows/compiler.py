"""Compile only typed target dependencies and freeze all content before execution."""
import json

from fastapi import HTTPException

from ..p2.repository import connect
from .definition_domain import DEFAULT_VIEWS, GraphDefinition, NODE_REGISTRY, error, result
from .definition_repository import _history, _validate, require_project
from .execution_domain import COMPILER_VERSION, digest, fail


def _freeze_source(db, pid, project, node):
    kind=node.type
    if kind=='brief':
        return {k:project[k] for k in ('title','concept','genre','visual_style','aspect_ratio')}
    if kind=='script':
        return {'content':project['script'],'source':'saved_project_script'}
    if kind=='storyboard':
        from ..visual_assets.application import shot_content
        return {'shots':[shot_content(r) for r in db.execute('SELECT * FROM shots WHERE project_id=? ORDER BY sort_order,id',(pid,))],
                'source':'saved_project_storyboard'}
    if kind in DEFAULT_VIEWS:
        from ..visual_assets.application import must_version, validate_version, approval
        row=must_version(db,pid,node.config['version_id'],kind=kind)
        m=validate_version(db,row,False)
        view=node.config.get('view',DEFAULT_VIEWS[kind]); purpose=node.config.get('purpose','reference')
        if view not in m['slot_assets']:
            fail(422,'MISSING_VIEW','指定固定版本没有所选视图')
        return {'entity_id':row['entity_id'],'version_id':row['id'],'version_digest':row['digest'],
                'kind':kind,'view':view,'purpose':purpose,'approved':bool(approval(db,row)),
                'asset':m['slot_assets'][view], 'manifest':m}
    if kind=='image_asset':
        from ..visual_assets.images import inspect_image
        return inspect_image(db,pid,node.config['asset_id'])
    if kind=='shot':
        from ..visual_assets.application import shot_content, latest_binding, binding_payload
        row=db.execute('SELECT * FROM shots WHERE id=? AND project_id=?',(node.config['shot_id'],pid)).fetchone()
        binding=latest_binding(db,pid,row['id'])
        version=db.execute('SELECT id FROM shot_versions WHERE project_id=? AND shot_id=? AND project_revision=? ORDER BY version DESC LIMIT 1',
                           (pid,row['id'],project['revision'])).fetchone()
        return {'shot':shot_content(row),'shot_version_id':version['id'] if version else None,
                'binding':binding_payload(db,binding) if binding else None}
    return {}


def compile_in_transaction(db, pid, request):
    project=require_project(db,pid)
    current=db.execute('SELECT definition_revision FROM canvas_custom_documents WHERE project_id=?',(pid,)).fetchone()
    if current is None or current['definition_revision']!=request.definition_revision:
        fail(409,'DEFINITION_CHANGED','画布定义已变化，请重新载入并预检')
    stored=_history(db,pid,request.definition_revision)
    graph=GraphDefinition.model_validate({k:stored[k] for k in ('schema_version','nodes','edges')})
    checked=_validate(db,pid,graph,targets=request.targets,complete=False)
    if not checked['structural_valid']: return checked,None
    closure=checked['target_closure']
    if not closure:
        return result([error('EMPTY_TARGETS','请选择至少一个可执行节点',blocking='execution')]),None
    chosen=set(closure)
    subset=GraphDefinition(nodes=[n for n in graph.nodes if n.id in chosen],
                           edges=[e for e in graph.edges if e.source in chosen and e.target in chosen])
    checked=_validate(db,pid,subset,targets=request.targets,complete=True)
    errors=checked['errors']
    video_ids={n.id for n in subset.nodes if n.type=='video'}
    for key,options in request.video_options.items():
        allowed={'768p','2k'} if request.mode=='real' else {'360P','480P','720P'}
        if key not in video_ids or (options.resolution is not None and options.resolution not in allowed):
            errors.append(error('INVALID_VIDEO_OPTIONS','视频参数或目标节点无效',key))
    sources={}
    if not errors:
        for n in subset.nodes:
            try: sources[n.id]=_freeze_source(db,pid,project,n)
            except HTTPException as exc:
                detail=exc.detail
                errors.append(error(detail.get('code','INVALID_REFERENCE') if isinstance(detail,dict) else 'INVALID_REFERENCE',
                                    detail.get('message','引用不可用') if isinstance(detail,dict) else str(detail),n.id,blocking='execution'))
    report=result(errors,checked['topological_order'],checked['target_closure'])
    if errors: return report,None
    # Position/viewport are presentation only; a layout write never changes this digest.
    nodes=[]
    for n in subset.nodes:
        item=n.model_dump(exclude={'position'})
        if n.type in DEFAULT_VIEWS:
            item['config']={'view':DEFAULT_VIEWS[n.type],'purpose':'reference',**item['config']}
        nodes.append(item)
    frozen={'compiler_version':COMPILER_VERSION,'project_id':pid,'project_revision':project['revision'],
            'definition_revision':request.definition_revision,'schema_version':1,'mode':request.mode,
            'targets':sorted(request.targets) if request.targets is not None else sorted(chosen),
            'target_closure':report['target_closure'],'topological_order':report['topological_order'],
            'nodes':sorted(nodes,key=lambda n:n['id']),
            'edges':sorted([e.model_dump() for e in subset.edges],key=lambda e:(e['target'],e['target_port'],e['order'],e['id'])),
            'sources':sources,'video_options':{k:v.model_dump(exclude_none=True) for k,v in request.video_options.items()},
            'aspect_ratio':project['aspect_ratio']}
    report['input_digest']=digest(frozen)
    return report,frozen


def compile_definition(pid,request):
    with connect() as db:
        db.execute('BEGIN')
        report,_=compile_in_transaction(db,pid,request)
        report.setdefault('input_digest',None)
        return report


def build_graph(snapshot, execute, checkpointer):
    """Actual DAG edges, including AND joins; identity is never the node's type."""
    from typing import Annotated, TypedDict
    from langgraph.graph import StateGraph, START, END
    from langgraph.types import interrupt

    def merge(left,right): return {**left,**right}

    class State(TypedDict):
        outputs: Annotated[dict,merge]

    graph=StateGraph(State)
    specs={n['id']:n for n in snapshot['nodes']}
    # Prefix also makes user IDs such as '__start__' safe native graph names.
    names={nid:'node_'+nid for nid in specs}
    for nid in specs:
        async def step(state,_nid=nid):
            while True:
                response=await execute(_nid,state.get('outputs',{}))
                if response['status'] in {'succeeded','failed','blocked'}:
                    return {'outputs':{_nid:response}}
                interrupt({'node_id':_nid,'status':response['status'],'reason_code':response.get('reason_code')})
        graph.add_node(names[nid],step)
    parents={nid:set() for nid in specs}; children={nid:set() for nid in specs}
    for e in snapshot['edges']:
        parents[e['target']].add(e['source']);children[e['source']].add(e['target'])
    for nid in specs:
        if parents[nid]: graph.add_edge([names[p] for p in sorted(parents[nid])],names[nid])
        else: graph.add_edge(START,names[nid])
        if not children[nid]: graph.add_edge(names[nid],END)
    return graph.compile(checkpointer=checkpointer)
