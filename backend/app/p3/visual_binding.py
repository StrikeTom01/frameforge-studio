"""Bind approved shot assets to model input before pricing/submission."""
from fastapi import HTTPException

def bind_parameters(project_id, parameters, *, db=None):
    p=dict(parameters)
    if '_source_shot' in p:
        raise HTTPException(422,'镜头来源由服务端记录，不能由客户端指定')
    p.pop('visual_binding',None)
    sid=p.get('shot_id')
    if not sid:
        if p.get('binding_digest'):raise HTTPException(422,'视觉绑定缺少镜头编号')
        return p
    if not isinstance(sid,str):
        raise HTTPException(422,'请重新载入镜头的已保存视觉绑定')
    if not p.get('binding_digest'):
        from ..p2.repository import connect
        from ..visual_assets.application import latest_binding
        def unbound(connection):
            freeze_source_shot(connection,project_id,p)
            if latest_binding(connection,project_id,sid):
                raise HTTPException(409,'此镜头已有视觉绑定，请重新载入准确版本后估价')
            return p
        if db is not None: return unbound(db)
        with connect() as connection: return unbound(connection)
    if not isinstance(p['binding_digest'],str):
        raise HTTPException(422,'请重新载入镜头的已保存视觉绑定')
    from ..visual_assets.application import resolve_shot_bindings, resolve_shot_bindings_in_transaction
    binding=(resolve_shot_bindings_in_transaction(db,project_id,sid,expected_digest=p['binding_digest'])
             if db is not None else resolve_shot_bindings(project_id,sid,expected_digest=p['binding_digest']))
    if binding['digest']!=p['binding_digest']:raise HTTPException(409,'镜头视觉引用已变化')
    refs=binding['references']
    purposes=[r['purpose'] for r in refs]
    if all(purpose=='reference' for purpose in purposes):
        expected_mode='reference' if refs else 'text-to-video'
    elif len(refs)==1 and purposes==['first_frame']:
        expected_mode='first-frame'
    elif len(refs)==2 and set(purposes)=={'first_frame','last_frame'}:
        expected_mode='first-last';refs=sorted(refs,key=lambda r:r['purpose']!='first_frame')
    else:
        raise HTTPException(422,'当前模型不支持混用首尾帧与通用参考，请在镜头引用中明确用途')
    ids=[r['asset_id'] for r in refs]
    if len(ids)>9 or len(set(ids))!=len(ids):raise HTTPException(422,'H3 参考图最多9张，不能重复引用同一图片')
    if p.get('mode','text-to-video')!=expected_mode:
        raise HTTPException(409,'生成方式与已保存的镜头参考用途不一致，请重新载入镜头')
    if p.get('image_asset_ids',ids)!=ids or p.get('images'):
        raise HTTPException(409,'图片或参考顺序与镜头绑定不一致，请重新保存绑定后估价')
    p['image_asset_ids']=ids
    p['visual_binding']={'id':binding['id'],'digest':binding['digest'],'shot_id':sid,'references':refs}
    return p


def freeze_source_shot(db,project_id,parameters):
    """Resolve trusted identity independently of optional visual references."""
    sid=parameters.get('shot_id')
    if not sid: return None
    if not isinstance(sid,str): raise HTTPException(422,'镜头编号格式无效')
    from ..production.application import current_version,content_reasons,require_project
    p=require_project(db,project_id)
    shot=db.execute('SELECT * FROM shots WHERE id=? AND project_id=?',(sid,project_id)).fetchone()
    if not shot: raise HTTPException(404,'当前项目中不存在该镜头')
    version=current_version(db,project_id,sid)
    reasons=content_reasons(db,p,shot,version)
    if reasons: raise HTTPException(409,'；'.join(reasons))
    return {'shot_id':sid,'shot_version_id':version['id'],'project_revision':p['revision']}


def validate_task_binding(db, project_id, parameters):
    """Recheck a server-frozen task without replacing its approved input or order."""
    source=parameters.get('_source_shot')
    if source:
        current=freeze_source_shot(db,project_id,{'shot_id':source['shot_id']})
        if current!=source: raise HTTPException(409,'任务来源镜头或上游内容已变化，请重新审核并生成')
        from ..visual_assets.application import latest_binding
        if latest_binding(db,project_id,source['shot_id']) and not parameters.get('_visual_binding'):
            raise HTTPException(409,'任务之后新增了镜头视觉绑定，请重新生成')
    frozen = parameters.get('_visual_binding')
    if not frozen:
        return  # Legacy/manual orders do not require a visual binding.
    from ..visual_assets.application import resolve_shot_bindings_in_transaction
    binding = resolve_shot_bindings_in_transaction(db, project_id, frozen['shot_id'], frozen['digest'])
    if binding['id'] != frozen['id']:
        raise HTTPException(409, '镜头绑定版本已变化')
    refs = binding['references']
    if parameters.get('mode') == 'first-last':
        refs = sorted(refs, key=lambda ref: ref['purpose'] != 'first_frame')
    tokens = [f'asset://{ref["asset_id"]}/{ref["sha256"]}' for ref in refs]
    if parameters.get('images', []) != tokens:
        raise HTTPException(409, '任务图片或顺序不再匹配已批准绑定')
