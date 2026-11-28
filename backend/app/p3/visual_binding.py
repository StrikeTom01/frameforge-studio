"""Bind approved shot assets to model input before pricing/submission."""
from fastapi import HTTPException

def bind_parameters(project_id, parameters, *, db=None):
    p=dict(parameters)
    p.pop('visual_binding',None)
    sid=p.get('shot_id')
    if not sid:
        if p.get('binding_digest'):raise HTTPException(422,'视觉绑定缺少镜头编号')
        return p
    if not isinstance(sid,str) or not isinstance(p.get('binding_digest'),str):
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


def validate_task_binding(db, project_id, parameters):
    """Recheck a server-frozen task without replacing its approved input or order."""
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
