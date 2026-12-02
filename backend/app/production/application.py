"""Read-only validity projection and atomic, explicit adoption. No provider calls."""
import hashlib
from pathlib import Path
from fastapi import HTTPException
from ..p2.repository import connect, ident, now, json_load
from ..p2 import repository as storage
from ..visual_assets.application import latest_binding, resolve_shot_bindings_in_transaction


def current_version(db, pid, sid):
    return db.execute('SELECT * FROM shot_versions WHERE project_id=? AND shot_id=? ORDER BY version DESC,rowid DESC LIMIT 1',(pid,sid)).fetchone()


def require_project(db, pid):
    p=db.execute('SELECT * FROM projects WHERE id=?',(pid,)).fetchone()
    if not p: raise HTTPException(404,'项目不存在')
    return p


def content_reasons(db, p, shot, version):
    reasons=[]
    if p['status']!='ready_for_generation': reasons.append('当前内容待审核：请先保存并完成人工审批')
    if not version or version['project_revision']!=p['revision']:
        reasons.append('当前镜头尚无匹配项目版本的快照，请重新审核分镜')
    if version:
        data=json_load(version['data_json'],{})
        if any(data.get(k)!=shot[k] for k in ('title','description','prompt','camera','duration_sec')):
            reasons.append('镜头正文已修改，请保存并重新审核分镜')
    approval=db.execute('''SELECT 1 FROM approvals a JOIN shot_versions v ON v.id=a.target_version_id
      WHERE a.project_id=? AND v.project_id=? AND a.target_type='storyboard' AND a.decision='approved'
      AND v.project_revision=? AND v.version=? LIMIT 1''',(p['id'],p['id'],p['revision'],version['version'] if version else -1)).fetchone()
    if not approval: reasons.append('缺少当前分镜批次的内容审批，请前往分镜审核')
    return reasons


def task_shot(db, task):
    params=json_load(task['parameters_json'],{})
    sid=params.get('shot_id') or (params.get('_visual_binding') or {}).get('shot_id')
    v=db.execute('SELECT * FROM shot_versions WHERE id=? AND project_id=?',(task['shot_version_id'],task['project_id'])).fetchone()
    if sid and v and sid!=v['shot_id']: return None
    return sid or (v['shot_id'] if v else None)


def task_assets(db, task):
    result=json_load(task['result_json'],{})
    urls=[result.get('artifact_url')]
    ids=[o.get('asset_id') for o in result.get('outputs',[]) if o.get('state')=='available']
    return [dict(a) for a in db.execute('SELECT * FROM assets WHERE project_id=?',(task['project_id'],)) if a['url'] in urls or a['id'] in ids]


def asset_hash(asset):
    if not asset or not asset['url'].startswith('/media/'): return None
    root=(storage.DATA_DIR/'media').resolve()
    path=(root/asset['url'][7:]).resolve()
    if not path.is_relative_to(root) or not path.is_file(): return None
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''): digest.update(chunk)
    return digest.hexdigest()


def candidate_reasons(db,p,shot,version,task,assets):
    reasons=content_reasons(db,p,shot,version)
    params=json_load(task['parameters_json'],{})
    if task_shot(db,task)!=shot['id']: reasons.append('任务不属于此镜头')
    if not version or task['shot_version_id']!=version['id']: reasons.append('任务属于旧镜头版本，请重新生成')
    if params.get('project_revision')!=p['revision']: reasons.append('上游内容已变化，请重新审核并生成')
    if task['status']!='completed': reasons.append('任务尚未完成，请查看任务状态')
    if task['kind']!='video' or task['mode']!='real': reasons.append('仅正式完成的视频可采用为成片；图片和本地样片仅供参考')
    if not any(a['media_type'].startswith('video/') and asset_hash(a) for a in assets): reasons.append('视频文件不可用，请检查任务交付')
    binding=latest_binding(db,p['id'],shot['id'])
    frozen=params.get('_visual_binding') or params.get('visual_binding')
    if binding or frozen:
        if not binding or not frozen or binding['id']!=frozen.get('id') or binding['digest']!=frozen.get('digest'):
            reasons.append('镜头视觉绑定已变化，请重新载入镜头并生成')
        else:
            try: resolve_shot_bindings_in_transaction(db,p['id'],shot['id'],frozen['digest'])
            except HTTPException as error: reasons.append(str(error.detail))
    return list(dict.fromkeys(reasons))


def adoption_payload(db,p,shot,version,row):
    if not row: return None
    task=db.execute('SELECT * FROM generation_tasks WHERE id=? AND project_id=?',(row['task_id'],p['id'])).fetchone()
    assets=task_assets(db,task) if task else []
    asset=next((a for a in assets if a['id']==row['asset_id']),None)
    reasons=candidate_reasons(db,p,shot,version,task,assets) if task else ['采用的任务不存在']
    if row['project_revision']!=p['revision'] or not version or row['shot_version_id']!=version['id']: reasons.append('已采用版本失效：上游或镜头版本已变化')
    if asset_hash(asset)!=row['asset_sha256']: reasons.append('已采用文件缺失或内容已变化，请核对交付')
    result=dict(row);result.pop('asset_sha256')
    return {**result,'asset':asset,'valid':not reasons,'invalid_reasons':list(dict.fromkeys(reasons))}


def latest_adoption(db,pid,sid):
    return db.execute('SELECT * FROM production_adoptions WHERE project_id=? AND shot_id=? ORDER BY rowid DESC LIMIT 1',(pid,sid)).fetchone()


def project_state(db,pid):
    p=require_project(db,pid); shots=[]
    tasks=db.execute('SELECT * FROM generation_tasks WHERE project_id=? ORDER BY created_at DESC,rowid DESC',(pid,)).fetchall()
    for shot in db.execute('SELECT * FROM shots WHERE project_id=? ORDER BY sort_order,created_at',(pid,)).fetchall():
        version=current_version(db,pid,shot['id']); candidates=[]; references=[]
        for task in tasks:
            if task_shot(db,task)!=shot['id']: continue
            assets=task_assets(db,task);reasons=candidate_reasons(db,p,shot,version,task,assets)
            candidates.append({k:task[k] for k in ('shot_version_id','kind','mode','status')}|{'task_id':task['id'],'assets':assets,'eligible':not reasons,'invalid_reasons':reasons})
        blockers=content_reasons(db,p,shot,version)
        if latest_binding(db,pid,shot['id']):
            try:
                binding=resolve_shot_bindings_in_transaction(db,pid,shot['id'])
                for ref in binding['references']:
                    a=db.execute('SELECT * FROM assets WHERE id=? AND project_id=?',(ref['asset_id'],pid)).fetchone()
                    if a: references.append(dict(a))
            except HTTPException as error: blockers.append(str(error.detail))
        adoption=adoption_payload(db,p,shot,version,latest_adoption(db,pid,shot['id']))
        shots.append({'shot_id':shot['id'],'current_shot_version_id':version['id'] if version else None,'candidates':candidates,'reference_assets':references,'adoption':adoption,'blockers':blockers})
    return {'project_id':pid,'project_revision':p['revision'],'shots':shots}


def read_project(pid):
    with connect() as db: return project_state(db,pid)


def adopt(pid,sid,body):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        p=require_project(db,pid)
        shot=db.execute('SELECT * FROM shots WHERE id=? AND project_id=?',(sid,pid)).fetchone()
        task=db.execute('SELECT * FROM generation_tasks WHERE id=? AND project_id=?',(body.task_id,pid)).fetchone()
        if not shot or not task: raise HTTPException(404,'项目内未找到镜头或任务')
        version=current_version(db,pid,sid)
        if p['revision']!=body.expected_revision or not version or version['id']!=body.expected_shot_version_id: raise HTTPException(409,'项目或镜头版本已变化，请刷新后重试')
        assets=task_assets(db,task); reasons=candidate_reasons(db,p,shot,version,task,assets)
        asset=next((a for a in assets if a['id']==body.asset_id and a['media_type'].startswith('video/')),None)
        digest=asset_hash(asset)
        if not digest: reasons.append('所选文件不是该任务的可用视频产出')
        if reasons: raise HTTPException(409,'；'.join(reasons))
        previous=latest_adoption(db,pid,sid)
        if previous and previous['task_id']==body.task_id and previous['asset_id']==body.asset_id and previous['asset_sha256']==digest:
            return adoption_payload(db,p,shot,version,previous)
        if (previous['id'] if previous else None)!=body.expected_adoption_id: raise HTTPException(409,'此镜头已由其他操作采用新版本，请刷新后确认')
        aid=ident()
        db.execute('INSERT INTO production_adoptions VALUES(?,?,?,?,?,?,?,?,?)',(aid,pid,sid,version['id'],p['revision'],body.task_id,body.asset_id,digest,now()))
        return adoption_payload(db,p,shot,version,latest_adoption(db,pid,sid))
