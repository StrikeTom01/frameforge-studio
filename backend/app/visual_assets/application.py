"""Visual domain commands. All writes use SQLite transactions, immutable manifests and CAS."""
import hashlib
import json
from fastapi import HTTPException
from .repository import connect, ident, now
from .images import inspect_image, public_image
from .domain import EntityCreate, VersionCreate, VersionApproval, BindingSave

SLOTS = {'character': {'front','side_left','side_right','back','portrait','sheet'},
         'scene': {'main','alternate','detail'}, 'style': {'reference'}}
CAPABILITIES = {'image_generation': {'enabled': False, 'reason': 'CAPABILITY_UNAVAILABLE：尚未接入可验收的图片生成模型，请上传已有图片'}}


def canonical(value): return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
def digest(value): return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def must_project(db, pid):
    row=db.execute('SELECT * FROM projects WHERE id=?',(pid,)).fetchone()
    if row is None: raise HTTPException(404,'项目不存在')
    return row


def must_entity(db,pid,eid,kind=None):
    row=db.execute('SELECT * FROM visual_entities WHERE id=? AND project_id=?',(eid,pid)).fetchone()
    if row is None or (kind and row['kind']!=kind): raise HTTPException(404,'视觉实体不存在或不属于当前项目/类型')
    return row


def must_version(db,pid,vid,eid=None,kind=None):
    row=db.execute('SELECT * FROM visual_versions WHERE id=? AND project_id=?',(vid,pid)).fetchone()
    if row is None or (eid and row['entity_id']!=eid): raise HTTPException(404,'版本不属于指定项目或实体')
    must_entity(db,pid,row['entity_id'],kind)
    return row


def approval(db,row):
    manifest=json.loads(row['manifest_json'])
    return db.execute("SELECT * FROM approvals WHERE project_id=? AND target_type=? AND target_version_id=? AND decision='approved' ORDER BY rowid LIMIT 1",
                      (row['project_id'],'visual_'+manifest['kind'],row['id'])).fetchone()


def version_payload(db,row):
    m=json.loads(row['manifest_json']); a=approval(db,row)
    return {**m,'id':row['id'],'digest':row['digest'],'created_at':row['created_at'],
            'slot_assets':{k:public_image(db,v) for k,v in m['slot_assets'].items()},
            'approved':a is not None,'approval_id':a['id'] if a else None,'approved_at':a['created_at'] if a else None}


def entity_payload(db,row):
    return {**dict(row),'versions':[version_payload(db,v) for v in db.execute('SELECT * FROM visual_versions WHERE entity_id=? ORDER BY version DESC',(row['id'],))],
            'variants':[{'id':v['id'],'key':v['variant_key']} for v in db.execute('SELECT * FROM visual_variants WHERE entity_id=? ORDER BY rowid',(row['id'],))]}


def receipt(db,pid,rid,request):
    if rid is None: return None
    row=db.execute('SELECT * FROM visual_command_receipts WHERE request_id=?',(str(rid),)).fetchone()
    if row:
        if row['project_id']!=pid or row['request_digest']!=digest(request): raise HTTPException(409,'请求编号已用于另一项操作')
        return json.loads(row['response_json'])
    return None


def save_receipt(db,pid,rid,request,response):
    if rid is not None: db.execute('INSERT INTO visual_command_receipts VALUES(?,?,?,?,?)',(str(rid),pid,digest(request),canonical(response),now()))


def create_entity(pid,body:EntityCreate):
    with connect() as db:
        must_project(db,pid)
        eid=ident()
        db.execute('INSERT INTO visual_entities VALUES(?,?,?,?,0,?)',(eid,pid,body.kind,body.name,now()))
        return entity_payload(db,must_entity(db,pid,eid))


def validate_version(db,row,require_approved=False):
    m=json.loads(row['manifest_json'])
    if digest(m)!=row['digest']: raise HTTPException(409,'版本摘要不一致')
    if require_approved and not approval(db,row): raise HTTPException(409,'必须先人工确认并锁定视觉版本')
    for info in m['slot_assets'].values():
        current=inspect_image(db,row['project_id'],info['asset_id'])
        if current!=info: raise HTTPException(409,'锁定图片已变化')
    if m['style_version_id']:
        style=must_version(db,row['project_id'],m['style_version_id'],kind='style')
        if style['digest']!=m['style_digest']: raise HTTPException(409,'风格版本已变化')
        validate_version(db,style,require_approved)
    return m


def create_version(pid,eid,body:VersionCreate):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        return create_version_in_transaction(db,pid,eid,body)


def create_version_in_transaction(db,pid,eid,body:VersionCreate):
    """Caller owns the write transaction, including command receipts."""
    must_project(db,pid); e=must_entity(db,pid,eid)
    if e['latest_version']!=body.expected_version: raise HTTPException(409,'视觉实体版本已变化，请刷新后重试')
    if set(body.slots)-SLOTS[e['kind']]: raise HTTPException(422,'此实体不支持指定的图片槽位')
    style_digest=None
    if body.style_version_id:
        if e['kind']=='style': raise HTTPException(422,'风格版本不能递归引用风格')
        style=must_version(db,pid,body.style_version_id,kind='style');validate_version(db,style)
        style_digest=style['digest']
    infos={slot:inspect_image(db,pid,aid,register=True) for slot,aid in body.slots.items()}
    for slot,info in infos.items():
        if e['kind']=='character':
            claimed=db.execute('SELECT entity_id FROM visual_image_claims WHERE asset_id=?',(info['asset_id'],)).fetchone()
            if claimed and claimed['entity_id']!=eid: raise HTTPException(409,'图片已经属于另一人物身份，请核对后使用独立上传的素材')
            db.execute('INSERT OR IGNORE INTO visual_image_claims VALUES(?,?)',(info['asset_id'],eid))
        # Semantic roles survive relabeling/re-uploading the same bytes; a contact sheet is not a frame.
        role='sheet' if slot=='sheet' else 'single_image'
        previous=db.execute('SELECT r.role FROM visual_image_roles r JOIN visual_images i ON i.asset_id=r.asset_id WHERE i.project_id=? AND i.sha256=?',(pid,info['sha256'])).fetchall()
        if any(r['role']!=role for r in previous): raise HTTPException(422,'接触板不能直接改标为单视图，请裁切并上传新的图片')
        db.execute('INSERT OR IGNORE INTO visual_image_roles VALUES(?,?)',(info['asset_id'],role))
    variant=db.execute('SELECT * FROM visual_variants WHERE entity_id=? AND variant_key=?',(eid,body.variant_key)).fetchone()
    variant_id=variant['id'] if variant else ident()
    if variant is None: db.execute('INSERT INTO visual_variants VALUES(?,?,?)',(variant_id,eid,body.variant_key))
    n=e['latest_version']+1
    m={'schema_version':1,'project_id':pid,'entity_id':eid,'kind':e['kind'],'version':n,'variant_id':variant_id,'variant_key':body.variant_key,
       'description':body.description,'attributes':body.attributes,'slots':body.slots,'slot_assets':infos,'style_version_id':body.style_version_id,'style_digest':style_digest}
    vid=ident()
    db.execute('INSERT INTO visual_versions VALUES(?,?,?,?,?,?,?,?)',(vid,eid,pid,n,variant_id,canonical(m),digest(m),now()))
    changed=db.execute('UPDATE visual_entities SET latest_version=? WHERE id=? AND latest_version=?',(n,eid,body.expected_version))
    if changed.rowcount!=1: raise HTTPException(409,'并发修改冲突')
    return version_payload(db,must_version(db,pid,vid))


def approve_version(pid,vid,body:VersionApproval):
    request={'operation':'approve_visual_version','version_id':vid,**body.model_dump(mode='json')}
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        must_project(db,pid)
        replay=receipt(db,pid,body.request_id,request)
        if replay is not None: return replay
        row=must_version(db,pid,vid)
        if not body.confirm: raise HTTPException(409,'请明确确认此版本的内容和图片一致性')
        if body.expected_digest!=row['digest']: raise HTTPException(409,'审核目标摘要已变化')
        m=validate_version(db,row)
        if m['kind']=='character':
            required={'front','back'}
            side='side_left' if 'side_left' in m['slots'] else 'side_right'
            required.add(side)
            if not required.issubset(m['slots']): raise HTTPException(409,'人物锁定需要正面、明确左/右侧面和背面三视图')
            if len({m['slot_assets'][k]['sha256'] for k in required})!=3: raise HTTPException(409,'正侧背三视图不能使用同一张图片重复填充')
        elif m['kind']=='scene' and 'main' not in m['slots']: raise HTTPException(409,'场景锁定需要主视图')
        elif m['kind']=='style' and not m['description'].strip() and not m['slots']: raise HTTPException(409,'风格需要描述或参考图片')
        if m['style_version_id']: validate_version(db,must_version(db,pid,m['style_version_id'],kind='style'),True)
        if not approval(db,row):
            db.execute('INSERT INTO approvals VALUES(?,?,NULL,?,?,?,?,?)',(ident(),pid,'visual_'+m['kind'],vid,'approved',canonical({'schema_version':1,'manifest_digest':row['digest'],'policy':'visual-assets-v1','review':'explicit-human-confirmation'}),now()))
        result=version_payload(db,row)
        save_receipt(db,pid,body.request_id,request,result)
        return result


def must_shot(db,pid,sid):
    row=db.execute('SELECT * FROM shots WHERE id=? AND project_id=?',(sid,pid)).fetchone()
    if row is None: raise HTTPException(404,'镜头不存在或不属于当前项目')
    return row


def shot_content(row):
    return {key:row[key] for key in ('id','project_id','title','description','prompt','camera','duration_sec')}


def latest_binding(db,pid,sid):
    return db.execute('SELECT * FROM visual_bindings WHERE project_id=? AND shot_id=? ORDER BY version DESC LIMIT 1',(pid,sid)).fetchone()


def resolve_ref(db,pid,ref,kind):
    row=must_version(db,pid,ref['version_id'],eid=ref['entity_id'],kind=kind)
    m=validate_version(db,row,True)
    info=m['slot_assets'].get(ref['view'])
    if info is None: raise HTTPException(422,'指定版本没有此视图')
    if ref['purpose'] in {'first_frame','last_frame'} and (ref['view']=='sheet' or kind=='style'):
        raise HTTPException(422,'接触板或风格参考不能作为首尾帧')
    return {**ref,'kind':kind,'version_digest':row['digest'],**info}


def resolve_refs(db,pid,characters,scene,style):
    result=[]; identities={}; seen=set()
    for ref in characters:
        if ref['entity_id'] in identities and identities[ref['entity_id']]!=ref['version_id']: raise HTTPException(422,'同一人物不能混用两个版本')
        identities[ref['entity_id']]=ref['version_id']
        key=(ref['entity_id'],ref['view'],ref['purpose'])
        if key in seen: raise HTTPException(422,'人物视图引用重复')
        seen.add(key); result.append(resolve_ref(db,pid,ref,'character'))
    if scene: result.append(resolve_ref(db,pid,scene,'scene'))
    if style: result.append(resolve_ref(db,pid,style,'style'))
    for purpose in ('first_frame','last_frame'):
        if sum(r['purpose']==purpose for r in result)>1: raise HTTPException(422,'首帧或尾帧只能有一个来源')
    return result


def binding_payload(db,row,check=True):
    m=json.loads(row['manifest_json']); reasons=[]
    if check:
        try:
            shot=must_shot(db,row['project_id'],row['shot_id'])
            if shot_content(shot)!=m['shot']: raise HTTPException(409,'镜头正文已变化，需重新核对绑定')
            refs=resolve_refs(db,row['project_id'],m['character_refs'],m['scene_ref'],m['style_ref'])
            if refs!=m['references'] or digest(m)!=row['digest']: raise HTTPException(409,'视觉依赖已变化')
        except HTTPException as error: reasons.append(str(error.detail))
    return {**m,'id':row['id'],'version':row['version'],'project_revision':row['project_revision'],'digest':row['digest'],
            'created_at':row['created_at'],'stale':bool(reasons),'stale_reasons':reasons}


def save_bindings(pid,sid,body:BindingSave):
    request={'operation':'save_visual_bindings','shot_id':sid,**body.model_dump(mode='json')}
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        p=must_project(db,pid);shot=must_shot(db,pid,sid)
        replay=receipt(db,pid,body.request_id,request)
        if replay is not None: return replay
        old=latest_binding(db,pid,sid);current_version=old['version'] if old else 0
        if p['revision']!=body.expected_revision or current_version!=body.expected_binding_version: raise HTTPException(409,'项目或镜头绑定版本已变化，请刷新后重试')
        if p['status'] not in {'storyboard_review','ready_for_generation'}: raise HTTPException(409,'请先完成剧本审核，再保存镜头视觉绑定')
        characters=[r.model_dump() for r in body.character_refs];scene=body.scene_ref.model_dump() if body.scene_ref else None;style=body.style_ref.model_dump() if body.style_ref else None
        references=resolve_refs(db,pid,characters,scene,style)
        m={'schema_version':1,'project_id':pid,'shot_id':sid,'shot':shot_content(shot),'character_refs':characters,'scene_ref':scene,'style_ref':style,'references':references}
        from ..workspace import snapshot_manual_content
        snapshot_manual_content(db,pid)
        changed=db.execute("UPDATE projects SET revision=revision+1,status='storyboard_review',updated_at=? WHERE id=? AND revision=?",(now(),pid,body.expected_revision))
        if changed.rowcount!=1: raise HTTPException(409,'项目版本冲突')
        db.execute("UPDATE shots SET status='draft' WHERE id=? AND project_id=?",(sid,pid))
        bid=ident()
        db.execute('INSERT INTO visual_bindings VALUES(?,?,?,?,?,?,?,?)',(bid,pid,sid,current_version+1,p['revision']+1,canonical(m),digest(m),now()))
        snapshot_manual_content(db,pid)
        db.execute('INSERT INTO events VALUES(?,?,?,?,?)',(ident(),pid,'visual_binding','镜头视觉绑定已保存新版本；原审批保留，当前分镜待重新审核',now()))
        row=latest_binding(db,pid,sid);result=binding_payload(db,row,False)
        save_receipt(db,pid,body.request_id,request,result)
        return result


def get_binding(pid,sid):
    with connect() as db:
        p=must_project(db,pid);must_shot(db,pid,sid);row=latest_binding(db,pid,sid)
        return binding_payload(db,row) if row else {'id':None,'project_id':pid,'shot_id':sid,'version':0,'project_revision':p['revision'],'digest':None,'character_refs':[],'scene_ref':None,'style_ref':None,'references':[],'stale':False,'stale_reasons':[]}


def resolve_shot_bindings(project_id,shot_id,expected_digest=None):
    """For approval/compiler/P3 integration. Never generates, approves, or changes data."""
    with connect() as db:
        return resolve_shot_bindings_in_transaction(db,project_id,shot_id,expected_digest)


def resolve_shot_bindings_in_transaction(db,project_id,shot_id,expected_digest=None):
    """Use the caller's transaction for atomic approval/task validation and persistence."""
    must_project(db,project_id);must_shot(db,project_id,shot_id)
    row=latest_binding(db,project_id,shot_id)
    if row is None: raise HTTPException(409,'镜头没有已保存的视觉绑定')
    if expected_digest is not None and row['digest']!=expected_digest: raise HTTPException(409,'镜头视觉绑定摘要不匹配')
    result=binding_payload(db,row)
    if result['stale']: raise HTTPException(409,'；'.join(result['stale_reasons']))
    result['references']=[public_image(db,ref) for ref in result['references']]
    return result


def catalog(pid):
    with connect() as db:
        must_project(db,pid)
        entities=[entity_payload(db,e) for e in db.execute('SELECT * FROM visual_entities WHERE project_id=? ORDER BY rowid',(pid,)).fetchall()]
        bindings=[binding_payload(db,b) for b in db.execute('''SELECT b.* FROM visual_bindings b JOIN shots s ON s.id=b.shot_id AND s.project_id=b.project_id
          WHERE b.project_id=? AND b.version=(SELECT MAX(v.version) FROM visual_bindings v WHERE v.project_id=b.project_id AND v.shot_id=b.shot_id) ORDER BY s.sort_order,s.id''',(pid,)).fetchall()]
        return {'entities':entities,'bindings':bindings,'capabilities':CAPABILITIES}
