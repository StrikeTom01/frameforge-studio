from fastapi.testclient import TestClient
from backend.app.main import app

client=TestClient(app)

def project():
    return client.post('/api/projects',json={'title':'Canvas document','concept':'Persistent canvas test fixture'}).json()

def test_layout_is_persistent_and_does_not_invalidate_content():
    p=project(); base=f'/api/projects/{p["id"]}/canvases/default'
    doc=client.get(base)
    assert doc.status_code==200
    assert len(doc.json()['nodes'])==5
    r=client.patch(base+'/layout',json={'expected_revision':0,'positions':{'art':{'x':180,'y':40}},'viewport':{'x':5,'y':10,'zoom':0.8}})
    assert r.status_code==200,r.text
    loaded=client.get(base).json()
    assert loaded['layout_revision']==1
    assert next(n for n in loaded['nodes'] if n['id']=='art')['position']=={'x':180,'y':40}
    assert loaded['viewport']['zoom']==0.8
    assert client.get(f'/api/projects/{p["id"]}').json()['revision']==p['revision']
    assert client.patch(base+'/layout',json={'expected_revision':0,'positions':{}}).status_code==409

def test_layout_rejects_unknown_node_and_invalid_position():
    p=project();url=f'/api/projects/{p["id"]}/canvases/default/layout'
    assert client.patch(url,json={'expected_revision':0,'positions':{'missing':{'x':1,'y':1}}}).status_code==422
    assert client.patch(url,json={'expected_revision':0,'positions':{'art':{'x':None,'y':1}}}).status_code==422
    assert client.get('/api/projects/not-a-project/canvases/default').status_code==404
