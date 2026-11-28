"""Independent offline supplemental Gate A contracts; synthetic inputs only."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from backend.tests.test_generation_atomicity import gateway, bound_project, quote_order
from backend.tests.test_visual_assets import client, project, entity, version, image, approve


def test_same_quote_concurrent_submissions_one_order(gateway):
    p, binding, params, refs = bound_project()
    order = quote_order(p, params)
    start = Barrier(2)
    async_submit = gateway.submit
    async def delayed(*args, **kwargs):
        await asyncio.sleep(0.15)
        return await async_submit(*args, **kwargs)
    gateway.submit = delayed
    def submit():
        start.wait(timeout=5)
        return client.post(f'/api/projects/{p["id"]}/generation-tasks', json=order)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: submit(), range(2)))
    assert all(r.status_code in (200,201) for r in results), [(r.status_code,r.text) for r in results]
    assert results[0].json()['id'] == results[1].json()['id']
    assert len(gateway.submissions) == 1
    assert len(client.get(f'/api/projects/{p["id"]}/generation-tasks').json()['tasks']) == 1


def test_style_pinned_history_and_explicit_change_invalidate_approval():
    p=project();pid=p['id'];sid=p['shots'][0]['id'];e=entity(pid,'style','FIXTURE style')
    v1=version(pid,e,{'reference':image(pid,'yellow')['id']});assert approve(pid,v1).status_code==200
    url=f'/api/projects/{pid}/shots/{sid}/visual-bindings'
    body={'expected_revision':p['revision'],'expected_binding_version':0,'style_ref':{'entity_id':e['id'],'version_id':v1['id'],'view':'reference','purpose':'reference'}}
    old=client.put(url,json=body);assert old.status_code==200
    p=client.post(f'/api/projects/{pid}/storyboard/approve').json()
    v2=version(pid,e,{'reference':image(pid,'cyan')['id']},expected=1);assert approve(pid,v2).status_code==200
    assert client.get(url).json()==old.json()
    assert client.get(f'/api/projects/{pid}').json()['status']=='ready_for_generation'
    new=client.put(url,json={**body,'expected_revision':p['revision'],'expected_binding_version':1,'style_ref':{**body['style_ref'],'version_id':v2['id']}})
    assert new.status_code==200 and new.json()['version']==2
    assert client.get(f'/api/projects/{pid}').json()['status']=='storyboard_review'
    vs=client.get(f'/api/projects/{pid}/visual-assets').json()['entities'][0]['versions']
    assert len(vs)==2 and all(v['approved'] for v in vs)
    assert next(v for v in vs if v['id']==v1['id'])['slots']==v1['slots']


def test_unconfigured_image_generation_has_no_fake_artifact():
    p=project();pid=p['id'];before=client.get(f'/api/projects/{pid}').json()
    r=client.post(f'/api/projects/{pid}/visual-assets/image-tasks')
    assert r.status_code==422
    assert client.get(f'/api/projects/{pid}').json()==before
    assert client.get(f'/api/projects/{pid}/generation-tasks').json()['tasks']==[]
