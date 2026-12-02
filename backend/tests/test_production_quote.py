"""A quote authorizes one shot identity independently of normalized model input."""
from copy import deepcopy

import pytest
from fastapi import HTTPException

from backend.app.p3 import connection
from backend.app.p2.repository import connect
from backend.tests.test_production import setup
from backend.tests.test_generation_atomicity import gateway, quote_order, client


PRICE = {'estimated_rmb': 1, 'maximum_rmb': 2, 'currency': 'CNY'}
PARAMETERS = {'prompt': '两个镜头完全相同的生成参数', 'duration_sec': 4,
              'resolution': '768p', 'mode': 'text-to-video'}


@pytest.mark.parametrize('original,replacement', [('s1','s2'),('s1',None),(None,'s1')])
def test_quote_freezes_identity_outside_model_normalization(monkeypatch,original,replacement):
    monkeypatch.setattr(connection,'quotes',{})
    monkeypatch.setattr(connection,'credential_id',lambda:'offline-credential')
    params={**PARAMETERS,**({'shot_id':original} if original else {})}
    quote=connection.issue_quote('p',1,params,PRICE)
    ticket=quote['quote_id']
    assert connection.quotes[ticket].get('shot_id')==original
    # Exact replay remains valid, including legacy manual no-shot creation.
    assert connection.validate_quote(ticket,'p',1,params,True,2)['project_id']=='p'
    params.pop('shot_id',None)
    if replacement: params['shot_id']=replacement
    with pytest.raises(HTTPException) as error:
        connection.validate_quote(ticket,'p',1,params,True,2)
    assert error.value.status_code==409


def test_legacy_quote_without_source_field_remains_manual_only(monkeypatch):
    monkeypatch.setattr(connection,'quotes',{})
    monkeypatch.setattr(connection,'credential_id',lambda:'offline-credential')
    ticket=connection.issue_quote('p',1,PARAMETERS,PRICE)['quote_id']
    connection.quotes[ticket].pop('shot_id',None)
    assert connection.validate_quote(ticket,'p',1,PARAMETERS,True,2)
    with pytest.raises(HTTPException):
        connection.validate_quote(ticket,'p',1,{**PARAMETERS,'shot_id':'s1'},True,2)


@pytest.mark.parametrize('change',['swap','drop','add'])
def test_http_quote_source_cannot_change_or_create_task_or_ledger(setup,gateway,change):
    _,p,s,_=setup
    response=client.post(f'/api/projects/{p["id"]}/shots',json={
        'title':'第二镜头','description':'同参数镜头','prompt':PARAMETERS['prompt'],
        'camera':'固定','duration_sec':4})
    assert response.status_code==201,response.text
    p=client.post(f'/api/projects/{p["id"]}/storyboard/approve').json()
    second=next(shot['id'] for shot in p['shots'] if shot['id']!=s)
    params={**PARAMETERS,**({'shot_id':s} if change!='add' else {})}
    original=quote_order(p,params)
    changed=deepcopy(original)
    if change=='drop': changed['parameters'].pop('shot_id')
    else: changed['parameters']['shot_id']=second
    response=client.post(f'/api/projects/{p["id"]}/generation-tasks',json=changed)
    assert response.status_code==409,response.text
    assert not gateway.submissions
    with connect() as db:
        for table in ('generation_tasks','usage_ledger'):
            assert db.execute(f'SELECT COUNT(*) FROM {table} WHERE project_id=?',(p['id'],)).fetchone()[0]==0
    # A rejected substitution does not consume or modify the original quote.
    accepted=client.post(f'/api/projects/{p["id"]}/generation-tasks',json=original)
    assert accepted.status_code==201,accepted.text
    replay=client.post(f'/api/projects/{p["id"]}/generation-tasks',json=original)
    assert replay.status_code==200 and replay.json()['id']==accepted.json()['id']
    assert len(gateway.submissions)==1
