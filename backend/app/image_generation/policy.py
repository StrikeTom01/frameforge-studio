"""Pure image intent plus local revision/reference authorization; no network."""
import json
from fastapi import HTTPException
from .domain import ImageInput, ImageTarget
from ..visual_assets import application as visual
from ..visual_assets.images import inspect_image, public_image


def target_manifest(db, pid, target):
    if not target: return None
    t = ImageTarget.model_validate(target)
    entity = visual.must_entity(db,pid,t.entity_id,t.kind)
    if t.slot not in visual.SLOTS[t.kind]: raise HTTPException(422,'此实体不支持该槽位')
    if entity['latest_version'] != t.expected_entity_version: raise HTTPException(409,'视觉实体版本已变化')
    if t.expected_entity_version and not t.base_version_id: raise HTTPException(409,'请选择明确的基版本以保留其它槽位')
    if t.kind=='scene' and not t.variant_key: raise HTTPException(422,'场景需要明确 variant_key')
    if t.base_version_id:
        row=visual.must_version(db,pid,t.base_version_id,t.entity_id,t.kind)
        m=visual.validate_version(db,row)
        if t.variant_key and t.variant_key != m['variant_key']: raise HTTPException(409,'场景变体与基版本不一致')
        return m
    return None


def snapshot(db, pid, revision, value):
    inp=ImageInput.model_validate(value).model_dump(mode='json')
    if inp['target'] is None: inp.pop('target')
    project=visual.must_project(db,pid)
    if project['revision']!=revision: raise HTTPException(409,'项目版本已变化，请重新估价')
    target=inp.get('target'); target_manifest(db,pid,target)
    refs=[]; hashes=set()
    for n, ref in enumerate(inp['references']):
        source=ref['source']; version_id=None; version_digest=None; source_entity=None
        if source['type']=='visual_version':
            v=visual.must_version(db,pid,source['version_id'],source['entity_id'])
            manifest=visual.validate_version(db,v)
            asset_id=manifest['slots'].get(source['slot'])
            if not asset_id: raise HTTPException(422,'引用版本没有该槽位')
            version_id=v['id']; version_digest=v['digest']; source_entity=v['entity_id']
            if ref['purpose'] in {'scene','style'} and manifest['kind'] != ref['purpose']:
                raise HTTPException(422,'引用用途与视觉实体类型不匹配')
        else: asset_id=source['asset_id']
        info=inspect_image(db,pid,asset_id)
        if min(info['width'],info['height'])<128 or not .25<=info['width']/info['height']<=4:
            raise HTTPException(422,'参考图片边长须至少128px，比例须在1:4至4:1之间')
        if info['sha256'] in hashes: raise HTTPException(422,'重复参考图片，请明确整理参考顺序')
        hashes.add(info['sha256'])
        if ref['purpose']=='identity':
            claim=db.execute('SELECT entity_id FROM visual_image_claims WHERE asset_id=?',(asset_id,)).fetchone()
            owner=claim['entity_id'] if claim else source_entity
            if not target or target['kind']!='character' or owner != target['entity_id']:
                raise HTTPException(409,'人物身份参考必须属于当前目标角色的已保存版本')
        refs.append(dict(ordinal=n,purpose=ref['purpose'],asset_id=asset_id,sha256=info['sha256'],
            source_version_id=version_id,source_version_digest=version_digest,
            preview_url=public_image(db,info)['url']))
    return dict(schema_version=1,project_id=pid,project_revision=revision,input=inp,references=refs)


def validate_execution(db, row, parameters):
    expected=parameters['_image_snapshot']
    current=snapshot(db,row['project_id'],expected['project_revision'],expected['input'])
    if current!=expected: raise HTTPException(409,'参考或目标已变化，请重新估价')


def retry_allowed(row, parameters):
    from ..p2.repository import connect
    if row['provider_job_id']: return True
    try:
        with connect() as db: validate_execution(db,row,parameters)
        return True
    except (HTTPException, ValueError, KeyError): return False
