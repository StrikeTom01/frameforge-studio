import pytest
from fastapi import HTTPException
from backend.tests.test_production import setup
from backend.app.p2.repository import connect
from backend.tests.test_generation_atomicity import gateway, quote_order, client


def test_source_without_binding_is_server_frozen_and_revalidated(setup):
    from backend.app.p3.visual_binding import bind_parameters, freeze_source_shot, validate_task_binding
    _,p,s,v=setup
    parameters=bind_parameters(p['id'],{'shot_id':s,'prompt':'edited'})
    with connect() as db:
        source=freeze_source_shot(db,p['id'],parameters)
        assert source=={'shot_id':s,'shot_version_id':v,'project_revision':p['revision']}
        validate_task_binding(db,p['id'],{'_source_shot':source})
        db.execute('UPDATE projects SET revision=revision+1 WHERE id=?',(p['id'],))
        with pytest.raises(HTTPException): validate_task_binding(db,p['id'],{'_source_shot':source})


def test_source_rejects_forgery_foreign_shot_and_dropped_saved_binding(setup):
    from backend.app.p3.visual_binding import bind_parameters,freeze_source_shot
    _,p,s,v=setup
    with pytest.raises(HTTPException): bind_parameters(p['id'],{'shot_id':s,'_source_shot':{'shot_id':'forged'}})
    with connect() as db:
        with pytest.raises(HTTPException): freeze_source_shot(db,p['id'],{'shot_id':'foreign'})
        with pytest.raises(HTTPException): freeze_source_shot(db,p['id'],{'shot_id':{'forged':'object'}})
        db.execute('INSERT INTO visual_bindings VALUES(?,?,?,?,?,?,?,?)',('binding-'+s,p['id'],s,1,p['revision'],'{}','digest','now'))
    with pytest.raises(HTTPException): bind_parameters(p['id'],{'shot_id':s})


def test_real_task_preserves_server_source_after_normalization_and_replay(setup,gateway):
    _,p,s,v=setup
    order=quote_order(p,{'shot_id':s,'prompt':'镜头独立描述','duration_sec':4,'resolution':'768p','mode':'text-to-video'})
    r=client.post(f'/api/projects/{p["id"]}/generation-tasks',json=order)
    assert r.status_code==201,r.text
    payload=r.json()
    assert payload['shot_version_id']==v and payload['parameters']['shot_id']==s
    assert '_source_shot' not in payload['parameters']
    assert gateway.submissions[0]['parameters']['_source_shot']=={'shot_id':s,'shot_version_id':v,'project_revision':p['revision']}
    again=client.post(f'/api/projects/{p["id"]}/generation-tasks',json=order)
    assert again.status_code==200 and again.json()['id']==payload['id']
    assert len(gateway.submissions)==1


def test_explicit_foreign_version_cannot_be_saved_on_task(setup,gateway):
    _,p,s,v=setup
    order=quote_order(p,{'shot_id':s,'prompt':'镜头独立描述','duration_sec':4,'resolution':'768p','mode':'text-to-video'})
    order['shot_version_id']='foreign-version-id'
    assert client.post(f'/api/projects/{p["id"]}/generation-tasks',json=order).status_code==409
    assert not gateway.submissions
