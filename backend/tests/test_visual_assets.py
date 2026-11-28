"""Visual asset contracts: isolated SQLite/media via conftest; no external models."""
import hashlib
import io
import json
import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from backend.app.main import app, DB, MEDIA_DIR

client = TestClient(app)


def project():
    r = client.post('/api/quick-projects', json={'concept': '湖边旅行者缓慢走过木桥，晨光照亮远山', 'duration_sec': 4, 'confirm_content': True, 'request_id': str(uuid4())})
    assert r.status_code == 201, r.text
    return r.json()


def entity(pid, kind='character', name='同名人物'):
    r = client.post(f'/api/projects/{pid}/visual-assets/entities', json={'kind': kind, 'name': name})
    assert r.status_code == 201, r.text
    return r.json()


def image(pid, color='red', data=None, mime='image/png'):
    if data is None:
        stream = io.BytesIO(); Image.new('RGB', (256, 256), color).save(stream, 'PNG'); data = stream.getvalue()
    r = client.post(f'/api/projects/{pid}/assets', files={'file': ('same.png', data, mime)})
    assert r.status_code == 201, r.text
    # Existing API returns the project, timestamps have second precision: identify by URL ID delta through filename/last inserted row.
    with sqlite3.connect(DB) as db:
        aid = db.execute('SELECT id FROM assets WHERE project_id=? ORDER BY rowid DESC LIMIT 1', (pid,)).fetchone()[0]
    return next(a for a in r.json()['assets'] if a['id'] == aid)


def version(pid, e, slots=None, expected=0, **extra):
    r = client.post(f'/api/projects/{pid}/visual-assets/entities/{e["id"]}/versions', json={'expected_version': expected, 'description': '人工制作设定', 'slots': slots or {}, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def character(pid):
    e = entity(pid)
    slots = {view: image(pid, color)['id'] for view, color in [('front','red'), ('side_left','green'), ('back','blue')]}
    return e, version(pid, e, slots)


def approve(pid, v, **changes):
    body = {'expected_digest': v['digest'], 'confirm': True, 'request_id': str(uuid4()), **changes}
    return client.post(f'/api/projects/{pid}/visual-assets/versions/{v["id"]}/approve', json=body)


def bind_body(p, e, v, **changes):
    return {'expected_revision': p['revision'], 'expected_binding_version': 0,
            'character_refs': [{'entity_id': e['id'], 'version_id': v['id'], 'view': 'front', 'purpose': 'reference'}], **changes}


def test_visual_catalog_and_capability_are_honest():
    p = project(); r = client.get(f'/api/projects/{p["id"]}/visual-assets')
    assert r.status_code == 200, r.text
    assert r.json()['entities'] == []
    assert r.json()['capabilities']['image_generation']['enabled'] is False
    assert client.post(f'/api/projects/{p["id"]}/visual-assets/image-tasks', json={}).status_code == 422


def test_two_same_name_identities_three_views_and_readback_are_isolated():
    p = project(); a, av = character(p['id']); b, bv = character(p['id'])
    assert a['id'] != b['id'] and av['id'] != bv['id']
    assert set(av['slots'].values()).isdisjoint(bv['slots'].values())
    assert approve(p['id'], av).status_code == 200
    listing = client.get(f'/api/projects/{p["id"]}/visual-assets').json()
    first = next(e for e in listing['entities'] if e['id'] == a['id'])['versions'][0]
    assert first['approved'] is True and first['slots'] == av['slots']
    for slot in first['slot_assets'].values():
        assert slot['width'] == slot['height'] == 256 and len(slot['sha256']) == 64


def test_version_cas_locks_old_slots_and_new_version_does_not_rebind_shot():
    p = project(); e, v = character(p['id']); assert approve(p['id'], v).status_code == 200
    url = f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}/visual-bindings'
    r = client.put(url, json=bind_body(p, e, v)); assert r.status_code == 200, r.text
    slots = {**v['slots'], 'side_left': image(p['id'], 'yellow')['id']}
    newer = version(p['id'], e, slots, expected=1)
    assert newer['version'] == 2 and newer['approved'] is False
    duplicate = client.post(f'/api/projects/{p["id"]}/visual-assets/entities/{e["id"]}/versions', json={'expected_version':1,'slots':slots})
    assert duplicate.status_code == 409
    binding = client.get(url).json()
    assert binding['character_refs'][0]['version_id'] == v['id']
    assert binding['stale'] is False
    old = next(item for item in client.get(f'/api/projects/{p["id"]}/visual-assets').json()['entities'][0]['versions'] if item['id'] == v['id'])
    assert old['slots'] == v['slots'] and old['approved'] is True


@pytest.mark.parametrize('case', ['foreign_asset','foreign_entity','bad_bytes','mime_mismatch','traversal'])
def test_invalid_assets_are_rejected_without_partial_versions(case):
    p = project(); e = entity(p['id']); target = p['id']
    if case == 'foreign_asset': a = image(project()['id'])
    elif case == 'foreign_entity':
        other = project(); e = entity(other['id']); a = image(p['id'])
    elif case == 'bad_bytes': a = image(p['id'], data=b'not an image')
    elif case == 'mime_mismatch': a = image(p['id'], mime='image/jpeg')
    else:
        a = image(p['id'])
        with sqlite3.connect(DB) as db: db.execute('UPDATE assets SET url=? WHERE id=?', ('/media/../../forbidden.png', a['id']))
    r = client.post(f'/api/projects/{target}/visual-assets/entities/{e["id"]}/versions', json={'expected_version':0,'slots':{'front':a['id']}})
    assert r.status_code in (404,422), r.text
    if case != 'foreign_entity':
        assert client.get(f'/api/projects/{p["id"]}/visual-assets').json()['entities'][0]['latest_version'] == 0


def test_incomplete_three_views_cannot_approve_and_sheet_cannot_be_first_frame():
    p = project(); e = entity(p['id']); partial = version(p['id'],e,{'front':image(p['id'])['id']})
    assert approve(p['id'],partial).status_code == 409
    slots = {view:image(p['id'],color)['id'] for view,color in [('front','red'),('side_left','green'),('back','blue'),('sheet','white')]}
    v = version(p['id'],e,slots,expected=1); assert approve(p['id'],v).status_code == 200
    body = bind_body(p,e,v); body['character_refs'][0].update(view='sheet',purpose='first_frame')
    r = client.put(f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}/visual-bindings',json=body)
    assert r.status_code == 422


def test_approval_digest_replay_is_idempotent_and_foreign_references_fail():
    p = project(); a,v = character(p['id']); b = entity(p['id']); key = str(uuid4())
    assert approve(p['id'],v,expected_digest='0'*64).status_code == 409
    first=approve(p['id'],v,request_id=key); second=approve(p['id'],v,request_id=key)
    assert first.status_code == second.status_code == 200 and first.json() == second.json()
    body=bind_body(p,b,v)
    assert client.put(f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}/visual-bindings',json=body).status_code == 404
    with sqlite3.connect(DB) as db:
        assert db.execute('SELECT COUNT(*) FROM approvals WHERE target_version_id=?',(v['id'],)).fetchone()[0] == 1


def test_binding_cas_resets_approval_preserves_history_and_blocks_old_quote():
    from backend.app.p3.connection import issue_quote,validate_quote
    from fastapi import HTTPException
    p=project(); e,v=character(p['id']); assert approve(p['id'],v).status_code == 200
    params={'prompt':p['concept'],'duration_sec':4,'resolution':'768p','aspect_ratio':'16:9'}
    ticket=issue_quote(p['id'],p['revision'],params,{'estimated_rmb':1,'maximum_rmb':1,'currency':'CNY'})
    url=f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}/visual-bindings'; body=bind_body(p,e,v)
    with sqlite3.connect(DB) as db: before=db.execute('SELECT COUNT(*) FROM approvals WHERE project_id=?',(p['id'],)).fetchone()[0]
    result=client.put(url,json=body); assert result.status_code == 200,result.text
    current=client.get(f'/api/projects/{p["id"]}').json()
    assert current['revision'] == p['revision']+1 and current['status'] == 'storyboard_review'
    assert client.put(url,json=body).status_code == 409
    with pytest.raises(HTTPException) as error: validate_quote(ticket['quote_id'],p['id'],current['revision'],params,True,1)
    assert error.value.status_code == 409
    with sqlite3.connect(DB) as db: assert db.execute('SELECT COUNT(*) FROM approvals WHERE project_id=?',(p['id'],)).fetchone()[0] == before
    r=client.post(f'/api/projects/{p["id"]}/generation-tasks',json={'mode':'dry_run','kind':'video'})
    assert r.status_code == 409


def test_scene_variants_are_fixed_and_two_shots_keep_distinct_bindings():
    p=project(); pid=p['id']; e=entity(pid,'scene','湖畔')
    day=version(pid,e,{'main':image(pid,'white')['id']},variant_key='day',attributes={'time_of_day':'day'})
    night=version(pid,e,{'main':image(pid,'black')['id']},expected=1,variant_key='night')
    assert approve(pid,day).status_code == approve(pid,night).status_code == 200
    second=client.post(f'/api/projects/{pid}/shots',json={'title':'夜景','prompt':'夜幕下的湖泊'}).json()
    first_id=p['shots'][0]['id'];second_id=next(s['id'] for s in second['shots'] if s['id']!=first_id)
    for sid,v in [(first_id,day),(second_id,night)]:
        current=client.get(f'/api/projects/{pid}').json()
        r=client.put(f'/api/projects/{pid}/shots/{sid}/visual-bindings',json={'expected_revision':current['revision'],'expected_binding_version':0,'scene_ref':{'entity_id':e['id'],'version_id':v['id'],'view':'main','purpose':'reference'}})
        assert r.status_code == 200,r.text
    assert client.get(f'/api/projects/{pid}/shots/{first_id}/visual-bindings').json()['scene_ref']['version_id']==day['id']
    assert client.get(f'/api/projects/{pid}/shots/{second_id}/visual-bindings').json()['scene_ref']['version_id']==night['id']


def test_hash_tampering_is_detected_at_approval_and_resolution():
    p=project();e,v=character(p['id']);assert approve(p['id'],v).status_code==200
    url=f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}/visual-bindings'
    assert client.put(url,json=bind_body(p,e,v)).status_code==200
    with sqlite3.connect(DB) as db: path=db.execute('SELECT url FROM assets WHERE id=?',(v['slots']['front'],)).fetchone()[0]
    Image.new('RGB',(256,256),'cyan').save(MEDIA_DIR/path.removeprefix('/media/'))
    assert client.get(url).json()['stale'] is True
    from backend.app.visual_assets.application import resolve_shot_bindings
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error: resolve_shot_bindings(p['id'],p['shots'][0]['id'])
    assert error.value.status_code==409


def test_manual_shot_edit_makes_saved_binding_stale_without_deleting_it():
    p=project();e,v=character(p['id']);assert approve(p['id'],v).status_code==200
    url=f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}/visual-bindings'
    saved=client.put(url,json=bind_body(p,e,v));assert saved.status_code==200
    client.patch(f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}',json={'prompt':'修改后的镜头内容，需要重新绑定核对'})
    r=client.get(url).json();assert r['stale'] is True and r['id']==saved.json()['id']


def test_schema_migration_is_idempotent_and_preserves_existing_rows():
    p=project();e,v=character(p['id'])
    from backend.app.visual_assets.repository import init_schema
    with sqlite3.connect(DB) as db: before={table:db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in ('projects','shots','assets','approvals','visual_entities','visual_versions')}
    init_schema();init_schema()
    with sqlite3.connect(DB) as db: after={table:db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in before}
    assert before==after


def test_resolved_images_order_urls_hashes_and_digest_precondition():
    p=project();pid=p['id'];e,v=character(pid);assert approve(pid,v).status_code==200
    scene=entity(pid,'scene','湖');sv=version(pid,scene,{'main':image(pid,'white')['id']},variant_key='清晨')
    style=entity(pid,'style','水彩');tv=version(pid,style,{'reference':image(pid,'yellow')['id']})
    assert approve(pid,sv).status_code==approve(pid,tv).status_code==200
    body=bind_body(p,e,v)
    body['character_refs'].append({**body['character_refs'][0],'view':'back'})
    body.update(scene_ref={'entity_id':scene['id'],'version_id':sv['id'],'view':'main'},
                style_ref={'entity_id':style['id'],'version_id':tv['id'],'view':'reference'})
    url=f'/api/projects/{pid}/shots/{p["shots"][0]["id"]}/visual-bindings'
    saved=client.put(url,json=body);assert saved.status_code==200,saved.text
    resolved=client.get(url+'/resolved',params={'expected_digest':saved.json()['digest']})
    assert resolved.status_code==200,resolved.text
    refs=resolved.json()['references']
    assert [r['view'] for r in refs]==['front','back','main','reference']
    assert [r['asset_id'] for r in refs]==[v['slots']['front'],v['slots']['back'],sv['slots']['main'],tv['slots']['reference']]
    for ref in refs:
        content=client.get(ref['url']);assert content.status_code==200
        assert hashlib.sha256(content.content).hexdigest()==ref['sha256']
    assert client.get(url+'/resolved',params={'expected_digest':'0'*64}).status_code==409
    assert resolved.json()['digest']==saved.json()['digest']


def test_binding_request_replay_does_not_increment_revision_twice():
    p=project();e,v=character(p['id']);assert approve(p['id'],v).status_code==200
    url=f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}/visual-bindings'
    body=bind_body(p,e,v,request_id=str(uuid4()))
    first=client.put(url,json=body);assert first.status_code==200,first.text
    second=client.put(url,json=body);assert second.status_code==200 and second.json()==first.json()
    assert client.get(f'/api/projects/{p["id"]}').json()['revision']==p['revision']+1
    body['character_refs'][0]['view']='back'
    assert client.put(url,json=body).status_code==409


def test_unapproved_dependencies_and_explicit_confirmation_cannot_be_bypassed():
    p=project();pid=p['id'];style=entity(pid,'style');sv=version(pid,style,description='铅笔素描')
    e,v=character(pid);v=version(pid,e,v['slots'],expected=1,style_version_id=sv['id'])
    url=f'/api/projects/{pid}/shots/{p["shots"][0]["id"]}/visual-bindings'
    assert client.put(url,json=bind_body(p,e,v)).status_code==409
    assert approve(pid,v).status_code==409
    assert approve(pid,sv,confirm=False).status_code==409
    assert approve(pid,sv).status_code==200
    assert approve(pid,v).status_code==200
    assert client.put(url,json=bind_body(p,e,v)).status_code==200
    # A new style candidate cannot silently change the old, approved dependency.
    version(pid,style,expected=1,description='改为油画')
    assert client.get(url+'/resolved').status_code==200


def test_character_asset_claim_and_sheet_relabeling_are_rejected():
    p=project();pid=p['id'];a,v=character(pid);b=entity(pid)
    r=client.post(f'/api/projects/{pid}/visual-assets/entities/{b["id"]}/versions',json={'expected_version':0,'slots':v['slots']})
    assert r.status_code==409
    sheet=image(pid,'white');version(pid,a,{**v['slots'],'sheet':sheet['id']},expected=1)
    duplicate=image(pid,'white')
    r=client.post(f'/api/projects/{pid}/visual-assets/entities/{a["id"]}/versions',json={'expected_version':2,'slots':{'front':duplicate['id']}})
    assert r.status_code==422
    assert next(e for e in client.get(f'/api/projects/{pid}/visual-assets').json()['entities'] if e['id']==a['id'])['latest_version']==2


def test_repeated_picture_cannot_stand_in_for_three_views():
    p=project();pid=p['id'];e=entity(pid)
    slots={slot:image(pid,'red')['id'] for slot in ('front','side_right','back')}
    v=version(pid,e,slots)
    assert approve(pid,v).status_code==409


def test_approval_rechecks_file_and_idempotency_key_targets():
    p=project();pid=p['id'];e,v=character(pid)
    with sqlite3.connect(DB) as db:path=db.execute('SELECT url FROM assets WHERE id=?',(v['slots']['front'],)).fetchone()[0]
    (MEDIA_DIR/path.removeprefix('/media/')).write_bytes(b'broken')
    assert approve(pid,v).status_code==409
    style=entity(pid,'style');s1=version(pid,style,description='粗颗粒胶片');key=str(uuid4())
    assert approve(pid,s1,request_id=key).status_code==200
    s2=version(pid,style,expected=1,description='柔光胶片')
    assert approve(pid,s2,request_id=key).status_code==409
    assert client.get(f'/api/projects/{pid}/visual-assets').json()['entities'][-1]['versions'][0]['approved'] is False


def test_concurrent_version_cas_has_exactly_one_winner():
    from concurrent.futures import ThreadPoolExecutor
    p=project();pid=p['id'];e=entity(pid,'style')
    url=f'/api/projects/{pid}/visual-assets/entities/{e["id"]}/versions'
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda description:client.post(url,json={'expected_version':0,'description':description}).status_code,['甲','乙']))
    assert sorted(results)==[201,409]
    assert len(client.get(f'/api/projects/{pid}/visual-assets').json()['entities'][0]['versions'])==1


def test_local_boundary_and_missing_binding_are_explicit():
    p=project();url=f'/api/projects/{p["id"]}/visual-assets'
    assert client.post(url+'/entities',json={'kind':'style','name':'外部'},headers={'origin':'https://untrusted.example'}).status_code==403
    assert client.get(url).json()['entities']==[]
    assert client.get(f'/api/projects/{p["id"]}/shots/{p["shots"][0]["id"]}/visual-bindings/resolved').status_code==409


def test_transaction_resolver_observes_callers_uncommitted_shot_change():
    from fastapi import HTTPException
    from backend.app.visual_assets.application import resolve_shot_bindings_in_transaction
    from backend.app.visual_assets.repository import connect
    p=project();e,v=character(p['id']);assert approve(p['id'],v).status_code==200
    sid=p['shots'][0]['id'];url=f'/api/projects/{p["id"]}/shots/{sid}/visual-bindings'
    r=client.put(url,json=bind_body(p,e,v));assert r.status_code==200
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        resolved=resolve_shot_bindings_in_transaction(db,p['id'],sid,r.json()['digest'])
        assert resolved['references'][0]['asset_id']==v['slots']['front']
        db.execute('UPDATE shots SET prompt=? WHERE id=?',('未提交的新镜头描述',sid))
        with pytest.raises(HTTPException) as error:resolve_shot_bindings_in_transaction(db,p['id'],sid)
        assert error.value.status_code==409
        db.rollback()
    assert client.get(url+'/resolved').status_code==200
