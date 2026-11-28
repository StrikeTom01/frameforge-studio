"""Versioned, closed node registry and pure C12 graph validation (no execution)."""
from __future__ import annotations

from copy import deepcopy
import heapq
import re
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAX_NODES = 100
MAX_EDGES = 200
VISUAL_VIEWS = {'character':['front','side_left','side_right','back','portrait','sheet'],
                'scene':['main','alternate','detail'], 'style':['reference']}
DEFAULT_VIEWS = {'character':'front','scene':'main','style':'reference'}
ID_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$'
Identifier = Annotated[str, Field(pattern=ID_PATTERN, max_length=128)]
Revision = Annotated[int, Field(strict=True, ge=0)]
VersionOne = Annotated[int, Field(strict=True, ge=1, le=1)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class Position(StrictModel):
    x: float = Field(ge=-100000, le=100000)
    y: float = Field(ge=-100000, le=100000)


class Viewport(Position):
    zoom: float = Field(ge=0.2, le=3)


class NodeDefinition(StrictModel):
    id: Identifier
    type: Identifier
    type_version: VersionOne = 1
    config: dict[str, Any] = Field(default_factory=dict, max_length=20)
    position: Position


class EdgeDefinition(StrictModel):
    id: Identifier
    source: Identifier
    source_port: Identifier
    target: Identifier
    target_port: Identifier
    order: int = Field(default=0, ge=0, le=MAX_EDGES)


class GraphDefinition(StrictModel):
    schema_version: VersionOne = 1
    nodes: list[NodeDefinition] = Field(max_length=MAX_NODES)
    edges: list[EdgeDefinition] = Field(max_length=MAX_EDGES)


class DefinitionUpdate(GraphDefinition):
    expected_revision: Revision


class ValidationRequest(GraphDefinition):
    targets: list[Identifier] | None = Field(default=None, max_length=MAX_NODES)


class LayoutUpdate(StrictModel):
    expected_revision: Revision
    positions: dict[Identifier, Position] = Field(default_factory=dict, max_length=MAX_NODES)
    viewport: Viewport | None = None


def port(ident, data_type, zh, en, *, required=None, multiple=False):
    item = dict(id=ident, type=data_type, label=zh, label_en=en)
    if required is not None:
        item.update(required=required, multiple=multiple)
    return item


def config_field(key, zh, en, field_type, required=False, **extra):
    return dict(key=key, label=zh, label_en=en, type=field_type, required=required, **extra)


def choice_field(key, zh, en, choices, default):
    labels={'front':'正面','side_left':'左侧','side_right':'右侧','back':'背面','portrait':'肖像','sheet':'设定表',
            'main':'主视图','alternate':'其他视角','detail':'细节','reference':'参考','first_frame':'首帧','last_frame':'尾帧'}
    return config_field(key,zh,en,'choice',default=default,
                        options=[{'value':v,'label':labels[v],'label_en':v.replace('_',' ').title()} for v in choices])


def node_spec(kind, zh, en, description, description_en, inputs=(), outputs=(), fields=(), display=False):
    properties = {}
    for field in fields:
        schema = dict(type='string', title=field['label'], maxLength=4000 if field['type'] == 'text' else 128)
        if field['type'] in {'asset', 'visual_version', 'shot'}:
            schema.update(pattern=ID_PATTERN, minLength=1)
        if field['type']=='choice':
            schema.update(enum=[o['value'] for o in field['options']],default=field['default'])
        properties[field['key']] = schema
    return dict(type=kind, type_version=1, label=zh, label_en=en,
                description=description, description_en=description_en,
                inputs=list(inputs), outputs=list(outputs), config_fields=list(fields),
                config_schema=dict(type='object', properties=properties, additionalProperties=False,
                                   required=[f['key'] for f in fields if f['required']]),
                display_only=display)


_specs = [
    node_spec('brief', '创意', 'Brief', '读取项目创意', 'Read the project concept',
              outputs=[port('brief','ProjectBrief','创意','Brief')]),
    node_spec('script', '剧本', 'Script', '读取项目已保存剧本，不生成文本', 'Read the existing saved project script',
              inputs=[port('brief','ProjectBrief','创意','Brief',required=False)],
              outputs=[port('script','ScriptVersion','剧本','Script')]),
]
for _kind, _zh, _en in [('character','角色','Character'), ('scene','场景','Scene'), ('style','风格','Style')]:
    _specs.append(node_spec(_kind, _zh, _en, '引用已保存的固定视觉版本', 'Reference a stored visual version',
                           outputs=[port(_kind, _en+'Version', _zh, _en)],
                           fields=[config_field('version_id',_zh+'版本',_en+' version','visual_version',True,kind=_kind),
                                   choice_field('view','视图','View',VISUAL_VIEWS[_kind],DEFAULT_VIEWS[_kind]),
                                   choice_field('purpose','用途','Purpose',['reference'] if _kind=='style' else ['reference','first_frame','last_frame'],'reference')]))
_specs.extend([
    node_spec('storyboard','分镜','Storyboard','读取项目已有分镜','Read existing project storyboard',
              inputs=[port('script','ScriptVersion','剧本','Script',required=False)],
              outputs=[port('storyboard','StoryboardVersion','分镜','Storyboard')]),
    node_spec('shot','镜头','Shot','引用项目已有镜头','Reference an existing project shot',
              inputs=[port('storyboard','StoryboardVersion','分镜','Storyboard',required=False),
                      port('characters','CharacterVersion','角色','Characters',required=False,multiple=True),
                      port('scene','SceneVersion','场景','Scene',required=False),
                      port('style','StyleVersion','风格','Style',required=False)],
              outputs=[port('shot','ShotVersion','镜头','Shot')],
              fields=[config_field('shot_id','镜头','Shot','shot',True)]),
    node_spec('image_asset','图片素材','Image asset','引用本项目已有图片素材','Reference an existing project image asset',
              outputs=[port('image','ImageAsset','图片','Image')],
              fields=[config_field('asset_id','图片素材','Image asset','asset',True)]),
    node_spec('video','视频生成','Video','视频执行由后续 C13 提供；保存不生成','Execution is provided by C13; saving does not generate video',
              inputs=[port('shot','ShotVersion','镜头','Shot',required=True),
                      port('images','ImageAsset','参考图片','Reference images',required=False,multiple=True)],
              outputs=[port('video','VideoArtifact','视频','Video')]),
    node_spec('output','输出','Output','接收视频工件','Receive a video artifact',
              inputs=[port('video','VideoArtifact','视频','Video',required=True)]),
    node_spec('comment','备注','Comment','仅展示，不参与执行','Display only; not executed',
              fields=[config_field('text','备注内容','Comment text','text')],display=True),
    node_spec('group','分组','Group','仅展示，不创建隐式依赖','Display only; does not create implicit dependencies',
              fields=[config_field('title','分组标题','Group title','string')],display=True),
])
NODE_REGISTRY = {item['type']: item for item in _specs}


def registry():
    return dict(schema_version=1, max_nodes=MAX_NODES, max_edges=MAX_EDGES, types=deepcopy(_specs))


def error(code, message, node_id=None, port_id=None, blocking='structure'):
    return dict(code=code, node_id=node_id, port_id=port_id, message=message, blocking=blocking)


def result(errors, topological_order=(), target_closure=()):
    return dict(valid=not errors, structural_valid=not any(e['blocking']=='structure' for e in errors),
                errors=errors, topological_order=list(topological_order), target_closure=list(target_closure))


def parse_request(model, payload):
    """Normalize Pydantic failures without echoing arbitrary payloads or NaN values."""
    try:
        return model.model_validate(payload), []
    except ValidationError as exc:
        errors = []
        for failure in exc.errors():
            loc = failure['loc']; node_id = None
            if len(loc)>1 and loc[0]=='nodes' and isinstance(loc[1],int):
                nodes = payload.get('nodes',[])
                if isinstance(nodes,list) and loc[1]<len(nodes) and isinstance(nodes[loc[1]],dict):
                    candidate = nodes[loc[1]].get('id')
                    node_id = candidate if isinstance(candidate,str) else None
            code = 'UNSUPPORTED_SCHEMA' if loc == ('schema_version',) else 'INVALID_GRAPH'
            errors.append(error(code, '.'.join(map(str,loc))+': '+failure['msg'],node_id))
        return None, errors


def validate_graph(graph: GraphDefinition, *, targets=None, complete=True):
    errors = []; nodes = {}; edge_ids=set(); connections=set(); incoming={}; adjacency={}; parents={}
    for n in graph.nodes:
        if n.id in nodes:
            errors.append(error('DUPLICATE_NODE','节点 ID 重复',n.id))
        nodes[n.id]=n
        spec=NODE_REGISTRY.get(n.type)
        if spec is None:
            errors.append(error('UNKNOWN_NODE_TYPE','未注册的节点类型',n.id)); continue
        fields={f['key']:f for f in spec['config_fields']}
        for key,value in n.config.items():
            if key not in fields:
                errors.append(error('UNKNOWN_CONFIG','未知配置字段: '+key,n.id)); continue
            field=fields[key]
            if not isinstance(value,str):
                errors.append(error('INVALID_CONFIG','配置必须是文本: '+key,n.id)); continue
            if field['type']=='choice' and value not in [o['value'] for o in field['options']]:
                errors.append(error('INVALID_CONFIG','配置选项无效: '+key,n.id))
            if field['type'] in {'asset','visual_version','shot'}:
                if value and not re.fullmatch(ID_PATTERN,value):
                    errors.append(error('INVALID_CONFIG','引用 ID 格式错误: '+key,n.id))
            elif len(value)>(4000 if field['type']=='text' else 128):
                errors.append(error('INVALID_CONFIG','配置超出长度限制: '+key,n.id))
        if n.type in DEFAULT_VIEWS and n.config.get('purpose','reference')!='reference' and (n.type=='style' or n.config.get('view',DEFAULT_VIEWS[n.type])=='sheet'):
            errors.append(error('INVALID_CONFIG','首尾帧只能选择角色或场景的单张视图',n.id))
        if complete:
            for key,field in fields.items():
                if field['required'] and not n.config.get(key):
                    errors.append(error('MISSING_CONFIG','请选择 '+field['label'],n.id,blocking='execution'))
    adjacency={key:set() for key in nodes}; parents={key:set() for key in nodes}
    for e in graph.edges:
        signature=(e.source,e.source_port,e.target,e.target_port)
        if e.id in edge_ids or signature in connections:
            errors.append(error('DUPLICATE_EDGE','边 ID 或连接重复',e.target,e.target_port))
        edge_ids.add(e.id); connections.add(signature)
        if e.source==e.target:
            errors.append(error('SELF_LOOP','节点不能连接自身',e.target,e.target_port))
        if e.source not in nodes or e.target not in nodes:
            errors.append(error('UNKNOWN_NODE','边引用了不存在的节点',e.target,e.target_port)); continue
        # Detect cycles even when a port is invalid; invalid edges never satisfy required inputs.
        adjacency[e.source].add(e.target); parents[e.target].add(e.source)
        source_spec=NODE_REGISTRY.get(nodes[e.source].type,{}); target_spec=NODE_REGISTRY.get(nodes[e.target].type,{})
        source=next((p for p in source_spec.get('outputs',[]) if p['id']==e.source_port),None)
        target=next((p for p in target_spec.get('inputs',[]) if p['id']==e.target_port),None)
        if source is None:
            errors.append(error('UNKNOWN_PORT','输出端口不存在',e.source,e.source_port))
        if target is None:
            errors.append(error('UNKNOWN_PORT','输入端口不存在',e.target,e.target_port))
        if source is None or target is None: continue
        if source['type']!=target['type']:
            errors.append(error('PORT_TYPE_MISMATCH','端口数据类型不匹配',e.target,e.target_port)); continue
        key=(e.target,e.target_port); incoming[key]=incoming.get(key,0)+1
        if incoming[key]>1 and not target['multiple']:
            errors.append(error('MULTIPLE_INPUTS','该输入端口只允许一条连接',e.target,e.target_port))
    if complete:
        for n in nodes.values():
            for p in NODE_REGISTRY.get(n.type,{}).get('inputs',[]):
                if p['required'] and not incoming.get((n.id,p['id'])):
                    errors.append(error('MISSING_INPUT','缺少必需输入: '+p['label'],n.id,p['id'],'execution'))
    degrees={key:len(parents[key]) for key in nodes}; ready=[key for key,d in degrees.items() if not d]
    heapq.heapify(ready); ordered=[]
    while ready:
        key=heapq.heappop(ready); ordered.append(key)
        for nxt in sorted(adjacency[key]):
            degrees[nxt]-=1
            if degrees[nxt]==0: heapq.heappush(ready,nxt)
    if len(ordered)!=len(nodes):
        errors.append(error('CYCLE_DETECTED','图中存在循环依赖',next(key for key in sorted(nodes) if degrees[key])))
        ordered=[]  # Never expose a partial order as a complete executable DAG.
    executable={key for key,n in nodes.items() if n.type in NODE_REGISTRY and not NODE_REGISTRY[n.type]['display_only']}
    ordered=[key for key in ordered if key in executable]
    selected=executable if targets is None else set(targets)
    for key in sorted(selected-executable):
        errors.append(error('UNKNOWN_TARGET','目标不存在或仅用于展示',key))
    closure=set(); pending=list(selected & executable)
    while pending:
        key=pending.pop()
        if key in closure: continue
        closure.add(key); pending.extend(parents[key]-closure)
    return result(errors,ordered,[key for key in ordered if key in closure])
